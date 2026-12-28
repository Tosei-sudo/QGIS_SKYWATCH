"""
The 分担 line of the observation dock, under the image: who holds the image
shown (core/obs/assignments.py), and a button to take it (「この画像を担当」),
or, when it is yours, to look it over and finish it (「点検して完了」: no
window when nothing is found, tsudo 2026-12-07; 「点検だけ」 on the
right-click) or give it back (「手放す」, only with none of one's records on it). An image someone else
holds says so in orange, so that nobody records it twice. In 協業 (the
default, `mode: "shared"`) everyone holding it is named, each with the
大分類 of the records they made in it, and anyone may join.

The bar keeps the assignments read (the 「分担と引き継ぎ」 dialog shares
them) and reads them again when they are a minute old and another image is shown.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton, QWidget

try:  # Qt6
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QAction

from . import theme
from ..core import edit_stamp
from ..core.obs.api import AssignmentRepository
from ..core.obs.api import (
    DONE, Assignment, holder_of, holders_of, is_shared, own_row, roots_by_person, assignment_roots_text as roots_text,
    open_elsewhere, same_person, TakenError, with_status,
)
from ..qgis_io.tasks import run_task
from .docks import ask_no, plain_label
from .obs_check_dialog import CHECK_STYLE

#: The hint of 「点検して完了」 (where one's records then go is added: the teams' 二重確認).
CHECK_TIP = ("この画像の自分の記録を点検して、担当を完了に。注意がなければそのまま完了、注意があれば窓で見せる"
             "（完了せずに見直すだけなら、右クリックの「点検だけ（完了しない）」）")

#: Seconds the assignments read stay fresh.
FRESH_S = 60
#: Days the 完了 rows are read back.
DONE_DAYS = 7


class AssignmentBar(QWidget):
    """「分担: …」 and its buttons (hidden without `assignments` in the settings file)."""

    #: The assignments were read again or changed.
    changed = pyqtSignal()
    #: An image's assignment written here (taken, 完了, given back): its id (the catalog's 分担 column reads it again).
    written = pyqtSignal(str)

    def __init__(self, dock, parent=None):
        super().__init__(parent)
        self.dock = dock
        self.items: list[Assignment] = []
        self.read_at = 0.0
        self.error = ""
        self._task = None
        self._again = False
        #: The rows of one image read again (another image shown): its task, and when each image's rows were read.
        self._image_task = None
        self._image_read_at: dict[str, float] = {}
        #: An image shown while everyone's rows were being read: its own are read after (they may have changed since).
        self._image_after: Optional[str] = None
        self._writing = None
        #: The image being taken because 「クリック記録」 started on it (claim()).
        self.claiming = None
        #: 協業: the image to take behind the recording once the one being taken is (claim_behind()), and what to call then.
        self._behind: Optional[tuple] = None
        #: Images recorded on while the table could not be reached (offline): taken once it answers (tsudo 2026-12-05).
        self.owed: dict[str, object] = {}
        self.image = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.label = plain_label(QLabel())
        self.label.setWordWrap(True)
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(self.label, 1)
        self.take_button = self._button(self.tr("この画像を担当"), self.tr("この画像を自分の担当に（設定によっては、他の人が担当中のときは担当不可）"), self.take)
        # 「完了」 is 「点検して完了」 (tsudo 2026-12-05/07): one's records looked over first; nothing found, 完了 at once
        # (no window); something found, its window. It stands out. Looking over only: 「点検だけ」 on the right-click.
        self.check_button = self._button(self.tr("点検して完了"), self.tr(CHECK_TIP), lambda: self.dock.ownership_part.check_assignment(self.holder()))
        theme.tint(self.check_button, CHECK_STYLE)
        self.check_only_action = QAction(self.tr("点検だけ（完了しない）"), self)
        self.check_only_action.setToolTip(self.tr("自分の記録を点検して窓で見せる（完了はしない。窓から完了も可能）"))
        self.check_only_action.triggered.connect(lambda _on=False: self.check_only())
        self.release_button = self._button(self.tr("手放す"), self.tr("この画像の担当を解除（自分の記録がないときだけ。あるときは点検して完了か、「分担…」でほかの人に渡す）"),
                                           self.give_back)
        self.list_button = self._button(self.tr("分担…"), self.tr("全員の分担と引き継ぎメモ"), lambda: self.dock.outputs_part.open_handover(0))
        self.setVisible(False)

    def check_only(self):
        """「点検だけ（完了しない）」: one's records on the image looked over, the window shown whatever was found."""
        x = self.holder()
        if x is None:
            return None
        return self.dock.ownership_part.check_assignment(x, look_only=True)

    def contextMenuEvent(self, event) -> None:  # noqa: N802 (Qt)
        """The right-click on the row (its buttons too): 「点検だけ（完了しない）」 while 「点検して完了」 is offered."""
        if not self.check_button.isVisible():
            super().contextMenuEvent(event)
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(self.check_only_action)
        self._menu = menu
        menu.popup(event.globalPos())
        event.accept()

    def _button(self, text: str, tip: str, slot: Callable) -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.clicked.connect(lambda _on=False: slot())
        self.layout().addWidget(b)
        return b

    # ---- the settings, the user ----------------------------------------------------

    @property
    def source(self):
        return self.dock.context.config.assignments

    def repository(self) -> AssignmentRepository:
        """The assignments table's reads and writes (データ窓口)."""
        return AssignmentRepository(self.dock.context.esri(), self.source, None)

    @staticmethod
    def user() -> str:
        return edit_stamp.user_name()

    def reset(self) -> None:
        """The settings changed: forget what was read."""
        self.items, self.read_at, self.error = [], 0.0, ""
        self._image_read_at = {}
        self.setVisible(self.source is not None)
        if self.source is not None and self.dock.isVisible():
            self.reload()
        self.render()

    # ---- reading ------------------------------------------------------------

    def reload(self, then: Optional[Callable[[], None]] = None) -> None:
        source = self.source
        if source is None:
            return
        if self._task is not None:
            # Read again once the running task ends (it may have read before a change).
            self._again = True
            return
        self._again = False

        repo = self.repository()

        def done(items) -> None:
            self._task = None
            if source is not self.source:
                return
            if self._again:
                self.reload(then)
                return
            self.items, self.read_at, self.error = items, time.monotonic(), ""
            self.render()
            self.changed.emit()
            if then:
                then()
            after, self._image_after = self._image_after, None
            if after:
                self.reload_image(after)

        def failed(message: str) -> None:
            self._task = None
            self.error = message
            self.render()
            if self._again:
                self.reload(then)

        # The rows done long ago are left: they only grow (a week back, as the dialog's 「完了も表示」 shows).
        since = time.time() * 1000 - DONE_DAYS * 86_400_000
        self._task = run_task(self.tr("分担の取得"), lambda _t: repo.load_assignments(done_since=since), done, failed)

    def show_image(self, image) -> None:
        """
        The dock shows another image (or the same again): its rows are read
        again when older than FRESH_S, only that image's (by its id: the
        table's index), not everyone's (2026-11-19, 200 people: each change of
        image read the whole table, which only grows).
        """
        self.image = image
        now = time.monotonic()
        if self.source is not None and self.dock.isVisible() and image is not None and \
                now - max(self.read_at, self._image_read_at.get(image.id, 0.0)) > FRESH_S:
            self.reload_image(image.id)
        self.render()

    def reload_image(self, image_id: str) -> None:
        """Reads the rows of one image again (in a task) and puts them in place of those read before."""
        source = self.source
        if source is None or not image_id or self._image_task is not None:
            return
        if self._task is not None:
            self._image_after = image_id
            return
        from ..core.esri import quote

        repo = self.repository()
        since = time.time() * 1000 - DONE_DAYS * 86_400_000
        where = f"{source.fields['imageId']} = {quote(image_id)}"

        def done(rows) -> None:
            self._image_task = None
            if source is not self.source:
                return
            self._image_read_at[image_id] = time.monotonic()
            items = [x for x in self.items if x.image_id != image_id] + list(rows)
            self.items = sorted(items, key=lambda x: (x.done, -(x.taken_at or 0), -(x.oid or 0)))
            self.error = ""
            self.render()
            self.changed.emit()

        def failed(message: str) -> None:
            self._image_task = None
            self.error = message
            self.render()

        self._image_task = run_task(self.tr("分担の取得"),
                                    lambda _t: repo.load_assignments(where, done_since=since), done, failed)

    def needs_claim(self, image) -> bool:
        """
        Whether starting 「クリック記録」 on `image` has to take it first: the
        table is set (and `claimOnRecord` not false) and, as last read, the
        image is not one's own.
        """
        source = self.source
        if source is None or image is None or not getattr(source, "claim_on_record", True):
            return False
        if self.shared:
            return own_row(self.items, image.id, self.user()) is None
        x = holder_of(self.items, image.id)
        return x is None or not same_person(x.assignee, self.user())

    def holders_now(self, image_id: str) -> Optional[Callable[[], list[str]]]:
        """
        Who holds an image now (its 担当 not 完了), read again from the table:
        a function to call in a task (確認の流れ: a 完了 takes over the records
        nobody else works on, review_flow.taken_over). None without the table.
        """
        source = self.source
        if source is None or not image_id:
            return None
        from ..core.esri import quote

        repo = self.repository()
        where = f"{source.fields['imageId']} = {quote(image_id)}"
        return lambda: [x.assignee for x in repo.load_assignments(where) if not x.done]

    def open_elsewhere(self, image) -> list[Assignment]:
        """One's 担当 not closed (作業中・保留) on other images than `image`, as last read: closed before recording on it."""
        return open_elsewhere(self.items, self.user(), image.id if image is not None else "")

    def offline(self) -> bool:
        """Whether the table's server is treated as down (一時的なオフライン作業): the gate waits, recording goes on."""
        work, source = getattr(self.dock.context, "offline", None), self.source
        return work is not None and source is not None and work.down(source.url)

    def owe(self, image) -> None:
        """Recorded on `image` offline: taken once the table answers (take_owed)."""
        if image is not None:
            self.owed[image.id] = image

    def take_owed(self, then: Optional[Callable[[], None]] = None) -> None:
        """The images recorded on offline, taken now one after another (協業: beside the others); `then` once all were tried."""
        if not self.owed or self.offline():
            return
        image_id, image = next(iter(self.owed.items()))
        del self.owed[image_id]

        def next_(_value=None) -> None:
            if self.owed:
                self.take_owed(then)
            elif then:
                then()

        if self.needs_claim(image):
            self.claim(image, next_, next_)
        else:
            next_()

    @property
    def shared(self) -> bool:
        """協業 (`assignments.mode: "shared"`, the default): several people may hold an image."""
        return self.source is not None and is_shared(self.source)

    def claim(self, image, done: Callable[[Assignment], None], failed: Callable[[str], None]) -> None:
        """
        Takes `image` for 「クリック記録」, checking again in the table (take():
        before and after adding). `failed`: someone else holds it, or the
        table could not be read or written (offline): recording is refused,
        as nobody can tell whether the work would be double.
        """
        source, user = self.source, self.user()
        if source is None or image is None:
            return
        if self.claiming is not None:
            return
        if not user:
            failed(self.tr("ユーザー名がないので分担は取得不可（管理者に連絡: editTracking.user）［E205］"))
            return
        repo = self.repository()
        now = int(time.time() * 1000)
        self.claiming = image

        def work(_task):
            return repo.take(image.id, user, now, image.name, image.time)

        def taken(x: Assignment) -> None:
            self.claiming = None
            if source is not self.source:
                failed(self.tr("設定が変わったため中止"))
                return
            # Known as one's own at once (the reading below may still be on its way).
            self.items = [x, *(i for i in self.items if i.oid is None or i.oid != x.oid)]
            self.render()
            self.changed.emit()
            self.written.emit(image.id)
            self.read_at = 0.0
            self.reload()
            done(x)

        def refused(message: str) -> None:
            self.claiming = None
            self.read_at = 0.0
            self.reload()
            self.render()
            failed(message)

        run_task(self.tr("分担の取得"), work, taken, refused)
        self.render()

    def claim_behind(self, image, done: Callable[[Assignment], None], failed: Callable[[str], None]) -> None:
        """
        協業: takes `image` while 「クリック記録」 already goes on (a slow
        server, tsudo 2026-11-28: nothing waits for it, since nobody is kept
        out and a failure only warns). One being taken already: this one is
        taken after it (the last asked, when the images were flipped through).
        """
        if self.source is None or image is None:
            return
        if self.claiming is not None:
            if self.claiming.id != image.id:
                self._behind = (image, done, failed)
            return

        def then(call: Callable, value) -> None:
            call(value)
            behind, self._behind = self._behind, None
            if behind is not None and self.needs_claim(behind[0]):
                self.claim_behind(*behind)

        self.claim(image, lambda x: then(done, x), lambda m: then(failed, m))

    def holder(self) -> Optional[Assignment]:
        """The row the buttons act on: one's own (協業), else whoever holds the image."""
        if self.image is None:
            return None
        if self.shared:
            return own_row(self.items, self.image.id, self.user())
        return holder_of(self.items, self.image.id)

    def _roots(self) -> dict[str, dict[str, int]]:
        """Of the image shown, the 大分類 each person recorded (協業's 「だれがどの分野」)."""
        book = getattr(self.dock, "book", None)
        if book is None or self.image is None:
            return {}
        return roots_by_person(book.records, self.image.id)

    def _shared_text(self, image) -> tuple[str, str]:
        """The line in 協業: everyone holding the image, with the 大分類 they recorded."""
        user = self.user()
        held = holders_of(self.items, image.id)
        roots = self._roots()

        def who(x: Assignment, name: str) -> str:
            counts = next((c for k, c in roots.items() if same_person(k, x.assignee)), None)
            extra = [s for s in (roots_text(counts), x.status if x.status != "作業中" else "") if s]
            return name + (f"（{'、'.join(extra)}）" if extra else "")

        mine = [x for x in held if same_person(x.assignee, user)]
        others = [x for x in held if not same_person(x.assignee, user)]
        if not held:
            done = [d for d in self.items if d.image_id == image.id and d.done]
            return self.tr("分担: 担当者なし") + (self.tr("（{who} さんが完了済み）").format(
                who="・".join(dict.fromkeys(d.assignee for d in done))) if done else ""), ""
        names = "・".join([who(x, self.tr("自分")) for x in mine[:1]] + [who(x, self.tr("{who} さん").format(who=x.assignee or self.tr("（名前なし）"))) for x in others])
        if mine and not others:
            return self.tr("分担: {who}が担当中").format(who=names), "color: #2e7d32;"
        if mine:
            return self.tr("分担: {who}で担当中（協業）").format(who=names), "color: #2e7d32;"
        return self.tr("分担: {who}が担当中。一緒に担当可能").format(who=names), "color: #1565c0;"

    def render(self) -> None:
        # No image chosen: hidden with the rest of the dock (tsudo 2026-11-10; everyone's 分担 is in the menu).
        if self.source is None or self.image is None:
            self.setVisible(False)
            return
        self.setVisible(True)
        image, x = self.image, self.holder()
        mine = x is not None and same_person(x.assignee, self.user())
        style = ""
        if self.error and not self.read_at:
            text = self.tr("分担の取得に失敗: {m}").format(m=self.error)
        elif self.shared and self.claiming is not None and self.claiming.id == image.id and x is None:
            # Taken behind the recording (claim_behind): it goes on meanwhile.
            text, style = self.tr("分担: 担当を取得中…（記録はそのまま継続可能）"), "color: #2e7d32;"
        elif self.shared:
            text, style = self._shared_text(image)
        elif x is None:
            done = [d for d in self.items if d.image_id == image.id and d.done]
            text = self.tr("分担: 担当者なし") + (self.tr("（{who} さんが完了済み）").format(who="・".join(d.assignee for d in done)) if done else "")
        elif mine:
            text = self.tr("分担: 自分が担当中（{s}）").format(s=x.status)
            style = "color: #2e7d32;"
        else:
            text = self.tr("分担: {who} さんが担当中（{s}）。重複作業に注意").format(who=x.assignee or self.tr("（名前なし）"), s=x.status)
            style = "color: #e65100; font-weight: bold;"
        self.label.setText(text)
        theme.tint(self.label, style, badge=True)
        busy = self._writing is not None or self.claiming is not None
        self.take_button.setVisible(image is not None and x is None)
        self.take_button.setText(self.tr("共同担当") if self.shared and image is not None and holders_of(self.items, image.id) else self.tr("この画像を担当"))
        self.check_button.setVisible(mine)
        if mine:
            # Where one's records go at 完了 (観測記録の二重確認, 2026-12-07: チームごと).
            hint = self.dock.ownership_part.double_check_hint()
            self.check_button.setToolTip(self.tr(CHECK_TIP) + (("\n" + hint) if hint else ""))
        self.release_button.setVisible(mine)
        for b in (self.take_button, self.check_button, self.release_button):
            b.setEnabled(not busy)

    # ---- changing ------------------------------------------------------------

    def _known(self, x: Assignment, new: Optional[Assignment]) -> None:
        """A row written here known at once (None: gone), before it is read again: what is asked next sees it."""
        same = (lambda i: i.oid == x.oid) if x.oid is not None else (lambda i: i is x)
        self.items = [new if same(i) else i for i in self.items if new is not None or not same(i)]

    def _run(self, what: str, work, done_text: str, image_id: str = "", then: Optional[Callable[[], None]] = None,
             failed_then: Optional[Callable[[str], None]] = None) -> None:
        if self._writing is not None:
            if failed_then:
                failed_then(self.tr("分担の更新中"))
            return

        def done(_result) -> None:
            self._writing = None
            self.dock.status.setText(done_text)
            self.read_at = 0.0
            self.reload()
            if image_id:
                self.written.emit(image_id)
            if then:
                then()

        def failed(message: str) -> None:
            self._writing = None
            self.dock.status.setText(message)
            self.read_at = 0.0
            self.reload()
            if failed_then:
                failed_then(message)

        self._writing = run_task(what, work, done, failed)
        self.render()

    def take(self, image=None) -> None:
        """Takes the image shown (or `image`) for oneself; refused when someone else holds it."""
        image = image or self.image
        source, user = self.source, self.user()
        if source is None or image is None:
            return
        if not user:
            self.dock.status.setText(self.tr("ユーザー名がないので分担は取得不可（管理者に連絡: editTracking.user）［E205］"))
            return
        repo = self.repository()
        now = int(time.time() * 1000)

        def work(_task):
            return repo.take(image.id, user, now, image.name, image.time)

        self._run(self.tr("分担の取得"), work, self.tr("{name} を担当に").format(name=image.name or image.id), image.id)

    def set_status(self, status: str, x: Optional[Assignment] = None, then: Optional[Callable[[], None]] = None,
                   failed: Optional[Callable[[str], None]] = None) -> None:
        """The row's 状態 (完了 comes from 点検: ObservationDock.check_assignment); `then` once written, `failed` if not."""
        x = x or self.holder()
        source = self.source
        if source is None or x is None:
            return
        repo = self.repository()
        new = with_status(x, status, int(time.time() * 1000))
        image = self.image if self.image is not None and self.image.id == x.image_id else None

        def written() -> None:
            self._known(x, new)
            # 完了 of an image not rated yet: the window of 画像の評価 (ui/review_bar.py; 「あとで」 closes it).
            bar = getattr(self.dock, "review_bar", None)
            if status == DONE and bar is not None and image is not None:
                bar.after_done(image)
            if then:
                then()

        self._run(self.tr("分担の更新"), lambda _t: repo.update(new, x),
                  self.tr("{name}: {s}").format(name=x.label, s=status), x.image_id, written, failed)

    def finish_imported(self, images: list[tuple], then: Optional[Callable[[], None]] = None) -> None:
        """
        観測記録の一括取り込み: each image recorded on taken and 完了 at once (its
        dry run was the 点検, tsudo 2026-12-05); an image someone else holds
        (排他) is left as it is and said.
        """
        source, user = self.source, self.user()
        if source is None or not user or not images:
            return
        repo = self.repository()
        now = int(time.time() * 1000)

        def work(_task):
            done, held = 0, []
            for image_id, name, t in images:
                try:
                    x = repo.take(image_id, user, now, name or "", t)
                except TakenError as e:
                    held.append(e.holder.label)
                    continue
                if not x.done:
                    repo.update(with_status(x, DONE, now), x)
                done += 1
            return done, held

        def finished(result) -> None:
            done, held = result
            text = self.tr("取り込んだ画像 {n} 件の担当を完了に").format(n=done)
            if held:
                text += self.tr("（ほかの人が担当中で残した画像: {names}）").format(names="・".join(held))
            self.dock.status.setText(text)
            self.read_at = 0.0
            self.reload()
            for image_id, _name, _t in images:
                self.written.emit(image_id)
            if then:
                then()

        def failed(message: str) -> None:
            self.dock.status.setText(self.tr("取り込んだ画像の担当は記録不可: {m}").format(m=message))

        run_task(self.tr("分担の更新"), work, finished, failed)

    def hand_to(self, x: Assignment, to: str, then: Optional[Callable[[], None]] = None,
                failed: Optional[Callable[[str], None]] = None) -> None:
        """「ほかの人に渡す」: the row's 担当者 becomes `to` (the records stay; they finish it)."""
        from dataclasses import replace

        to = to.strip()
        if self.source is None or x is None or not to or same_person(to, x.assignee):
            if failed:
                failed(self.tr("渡す相手がいない"))
            return
        repo = self.repository()
        new = replace(x, assignee=to)

        def written() -> None:
            self._known(x, new)
            if then:
                then()

        self._run(self.tr("分担の更新"), lambda _t: repo.update(new, x),
                  self.tr("{name} を {who} さんに").format(name=x.label, who=to), x.image_id, written, failed)

    def give_back(self, x: Optional[Assignment] = None, confirm: bool = True, then: Optional[Callable[[], None]] = None,
                  failed: Optional[Callable[[str], None]] = None) -> None:
        """
        「解除」 (手放す): the row deleted. Not with one's records left on the image
        (tsudo 2026-12-05: they would stay 作業中 with nobody to finish them):
        点検して完了 or ほかの人に渡す instead.
        """
        x = x or self.holder()
        source = self.source
        if source is None or x is None:
            return
        if not self.dock.ownership_part.records_read(x.image_id):
            # A shared store's image not read here (the 分担 window's other rows): its records read first, so that one's
            # records there are not left 作業中 with nobody to finish them (tsudo 2026-12-05: 抜け穴).
            self.dock.ownership_part.read_records_of(x.image_id, lambda: self.give_back(x, confirm, then, failed),
                                                     lambda m: failed(m) if failed else self.dock.status.setText(m))
            return
        own = self.dock.ownership_part.own_records_on(x.image_id, x.assignee)
        if own:
            message = self.tr("{name} に自分の記録が {n} 件あるため解除不可（点検して完了か、ほかの人に渡す）").format(name=x.label, n=own)
            self.dock.status.setText(message)
            if failed:
                failed(message)
            return
        if confirm and not ask_no(self, self.tr("分担を手放す"), self.tr("{name} の担当を解除").format(name=x.label), yes=self.tr("手放す")):
            if failed:
                failed("")
            return
        repo = self.repository()

        def written() -> None:
            self._known(x, None)
            if then:
                then()

        self._run(self.tr("分担の解除"), lambda _t: repo.release(x), self.tr("{name} の担当を解除").format(name=x.label), x.image_id,
                  written, failed)
