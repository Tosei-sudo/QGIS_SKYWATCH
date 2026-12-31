"""
観測記録ドックの担当の決まり (tsudo 2026-12-05, 観測記録の品質保証): every
change to an image's records or areas is made on one's own 担当 of it,
taken without a word (as 「クリック記録」 took it before); before that, one's
担当 not closed on other images are closed first (点検して完了・ほかの人に
渡す・手放す, ui/obs_check_dialog.py). 「点検して完了」 looks over one's
work on an image before its 完了 (core/obs/self_check.py) and, nothing
found, finishes it without a window (tsudo 2026-12-07). QGIS closed half way: at
the next start one's 担当 still open are shown, and the form being typed
comes back as a record not saved (保存できなかった観測記録).

One's 担当 with one's records on it is not left (tsudo 2026-12-05 「担当をとって
記録した場合はそこから離れられないような仕組みに」): another image chosen in any
way (▶◀, the image list, the layer panel, the catalog, a record's image) takes
the dock back to it and asks it closed first (点検して完了・ほかの人に渡す);
then the dock goes on to the image asked for. Its image closed: asked too.

Not under it: a store without the 分担 table (or `claimOnRecord: false`),
changes over several images at once (一括編集 of many images, a thing's
records removed), 判読の練習 (taken as before, nothing asked), what follows the classification or the image's own facts
(名前・統合・分類の同期・撮像日時), and while the table's server cannot be
reached (offline: the images recorded on are taken when it answers, then
their 担当 are shown to be closed).

A part of the dock (part.py).
"""
from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Optional

from qgis.PyQt.QtCore import QTimer

from ...core import audit, edit_stamp
from ...core.obs.api import (
    IMPOSSIBLE_MOVE, UNHANDLED, AiMatch, CheckSettings, FormValues, ObservedImage, RecordQuery, check_image, is_mine, open_elsewhere, own_row,
    same_person,
)
from ...core.obs.api import DONE, areas_at, reviews as review_model
from ...qgis_io.closing import delete_later
from ...qgis_io.geometry import from_wgs84
from ...qgis_io.prefs import observations as obs_prefs
from ..docks import plain_tip
from ..obs_check_dialog import BACK_ONLINE, GATE, LEAVE, START, CheckDialog, OpenWorkDialog
from ...qgis_io.tasks import run_task
from .part import Part

#: How often (ms) the form being typed is kept (QGIS closed half way).
BACKUP_MS = 5_000


class OwnershipPart(Part):
    """観測記録ドックの担当の決まり."""

    # ---- whose records ----------------------------------------------------------

    def own_records_on(self, image_id: str, user: str = "") -> Optional[int]:
        """One's living records on an image, of those read (None: the image's records are not read)."""
        dock = self.dock
        book = dock.book
        if book is None:
            return 0
        names = dock.view_part.my_names() if not user or any(same_person(user, n) for n in dock.view_part.my_names()) else [user]
        with book.lock:
            return sum(1 for o in book.records if o.image_id == image_id and o.deleted_at is None and is_mine(o.recorded_by, names))

    def image_named(self, image_id: str, name: str = "", t: Optional[int] = None) -> Optional[ObservedImage]:
        """An image by its id: the open one, else as a record (or a 担当) names it."""
        book = self.dock.book
        if book is None or not image_id:
            return None
        found = next((e for e in book.images if e.id == image_id), None)
        if found is not None:
            return found
        o = next((r for r in book.records if r.image_id == image_id), None)
        return ObservedImage(image_id, name or (o.image_name if o else "") or image_id, t if t is not None else (o.image_time if o else None))

    def image_of_records(self, rows: Iterable[Any]) -> Optional[ObservedImage]:
        """The one image some records (or areas) are on; None when on several (or none)."""
        ids = {getattr(r, "image_id", "") for r in rows}
        ids.discard("")
        if len(ids) != 1:
            return None
        return self.image_named(next(iter(ids)))

    # ---- the rule: one's own 担当 before a change ----------------------------------------

    def holds_image(self, image_id: str) -> bool:
        """
        Whether one holds an image's 担当 now (作業中・保留, as the 分担 was last
        read): a sure record put right there is 作業中 again and reviewed at its
        完了 (book.holds_image; tsudo 2026-12-05 「担当中の画像の分は回す」).
        Plain Python: asked from tasks too.
        """
        bar = getattr(self.dock, "assignment_bar", None)
        if bar is None or not image_id or bar.source is None:
            return False
        return own_row(list(bar.items), image_id, bar.user()) is not None

    def owns(self, image, again: Callable[[], Any], take: Optional[Callable[[Any, Callable[[], Any]], None]] = None,
             records: Iterable[Any] = ()) -> bool:
        """
        Whether a change on `image` may be made now: it is one's own 担当, or
        taken now (協業: behind the change). Otherwise (one's 担当 on another
        image not closed; 排他: being taken) False, and `again` runs once it
        may (nothing, when given up). `take(image, again)`: how 排他 takes it
        (「クリック記録」 its own way), instead of _claim_first. `records`: the
        records changed, when sure ones only: put right afterwards, outside
        the 担当 (tsudo 2026-12-05; reviewed again only on an image one holds
        the 担当 of: holds_image). Never for someone who only looks (look_only.py).
        """
        dock = self.dock
        if dock.look_only_part.refused():
            return False
        records = list(records)
        book = getattr(dock, "book", None)
        if records and book is not None and book.reviews is not None and all(review_model.is_sure(o) for o in records):
            return True
        bar = getattr(dock, "assignment_bar", None)
        if bar is None or image is None or not bar.needs_claim(image):
            return True
        if bar.offline():
            # The table cannot be reached: the work goes on, the image taken once it answers (tsudo 2026-12-05).
            bar.owe(image)
            return True
        # 判読の練習 (an exercise running): its own flow, image after image; taken as before, nothing asked.
        practising = getattr(dock, "exercise_store", None) is not None
        dialog = self.open_work_dialog()
        if dialog is not None and dialog.why == GATE and not practising:
            # Already asked (for this change or another): that window first.
            dialog.raise_()
            dialog.activateWindow()
            return False
        rows = bar.open_elsewhere(image) if not practising else []
        if rows:
            self.ask_open_work(rows, GATE, image, again)
            return False
        if bar.shared:
            dock.modes_part.claim_behind(image)
            return True
        (take or self._claim_first)(image, again)
        return False

    def _claim_first(self, image, again: Callable[[], Any]) -> None:
        """排他: the image taken first; the change once it is one's own, refused when someone else holds it."""
        dock = self.dock
        bar = dock.assignment_bar
        if bar.claiming is not None:
            dock.say(self.tr("{name} の担当を取得中…").format(name=bar.claiming.name or bar.claiming.id))
            return
        dock.say(self.tr("{name} の担当を取得中…").format(name=image.name or image.id))

        def done(_x) -> None:
            dock.say(self.tr("{name} の担当を開始").format(name=image.name or image.id))
            again()

        def failed(message: str) -> None:
            text = self.tr("担当は取得不可のため記録しない: {m}").format(m=message)
            dock.say(text)
            dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(text))

        bar.claim(image, done, failed)

    # ---- one's 担当 with one's records not left (tsudo 2026-12-05) ----------------------------

    def work_to_finish(self, image) -> list:
        """
        One's 担当 not closed on images other than `image` with one's records
        on them (of those read): what keeps the dock from going to `image`.
        None under it: no 分担 table (or `claimOnRecord: false`), offline, 判読の練習.
        """
        bar = getattr(self.dock, "assignment_bar", None)
        if bar is None or image is None or bar.source is None or not getattr(bar.source, "claim_on_record", True) \
                or bar.offline() or getattr(self.dock, "exercise_store", None) is not None:
            return []
        return [x for x in bar.open_elsewhere(image) if self.own_records_on(x.image_id)]

    def hold_to_work(self) -> bool:
        """
        The image recorded on changed (_went): with one's 担当 with records
        open on another image, the dock goes back to it (when it is still
        open or listed) and asks it closed first; once it is, on to the image
        asked for. True when it went back (nothing else to do).
        """
        dock = self.dock
        book = dock.book
        target = book.current if book is not None else None
        rows = self.work_to_finish(target)
        if not rows:
            return False
        back = next((i for x in rows for i in book.images if i.id == x.image_id), None)
        if back is not None:
            book.go_to(back.id)
            dock.images_part.choose_layer_of(book.current)
            dock.view_part.render()
        dock.say(self.tr("{name} の担当が未完了のため移動不可（点検して完了するか、ほかの人に渡す）").format(name=rows[0].label))
        dialog = self.open_work_dialog()
        if dialog is not None and dialog.why == LEAVE:
            dialog.raise_()
            dialog.activateWindow()
        else:
            target_id = target.id
            self.ask_open_work(rows, LEAVE, target, lambda: self._move_on(target_id))
        return back is not None

    def _move_on(self, image_id: str) -> None:
        """The 担当 closed: on to the image that was asked for (when still there)."""
        book = self.dock.book
        if book is None or (book.current is not None and book.current.id == image_id):
            return
        self.dock.images_part.go_to(image_id)

    def image_left(self, was) -> None:
        """
        The image recorded on went from the project (its layers removed, its
        listing ended) while one's 担当 with records on it is open: asked
        closed (its image opened again from the window to go on).
        """
        dock = self.dock
        if was is None or dock.book is None or not dock.isVisible():
            return
        if any(i.id == was.id for i in dock.book.images):
            return
        rows = [x for x in self.work_to_finish(dock.book.current) if x.image_id == was.id]
        if not rows or self.open_work_dialog() is not None:
            return
        dock.say(self.tr("{name} を閉じたが、担当は未完了（点検して完了するか、ほかの人に渡す）").format(name=rows[0].label))
        self.ask_open_work(rows, LEAVE, dock.book.current)

    # ---- one's 担当 not closed --------------------------------------------------------

    def ask_open_work(self, rows: list, why: str, image=None, again: Optional[Callable[[], Any]] = None) -> Optional[OpenWorkDialog]:
        """The window of one's 担当 not closed (GATE: before `image`; then `again` once all are closed)."""
        old = getattr(self, "_open_work", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                pass
        target = (image.name or image.id) if image is not None else ""
        dialog = OpenWorkDialog(rows, why, self._open_work_act, lambda image_id: self._count_or_read(image_id), target, self.dock)
        self._open_work = dialog
        if again is not None:
            dialog.accepted.connect(lambda: QTimer.singleShot(0, again))
        dialog.finished.connect(lambda _r: setattr(self, "_open_work", None) if getattr(self, "_open_work", None) is dialog else None)
        dialog.finished.connect(lambda _r: delete_later(dialog))  # (one for every image otherwise stays with the dock)
        dialog.open()
        self._read_for(rows, dialog)
        return dialog

    def _count_or_read(self, image_id: str) -> Optional[int]:
        return self.own_records_on(image_id) if self.records_read(image_id) else None

    def records_read(self, image_id: str) -> bool:
        """Whether one's records on an image can be counted: a local store, or a shared one's image read (open, or read for this)."""
        book = self.dock.book
        if book is None or not book.scoped or image_id in getattr(self, "_read_images", set()):
            return True
        return any(i.id == image_id for i in book.images) and not book.needs_around(image_id)

    def read_records_of(self, image_id: str, then: Callable[[], None], failed: Callable[[str], None]) -> None:
        """A shared store: the records of an image read (to count one's own: 手放す only without), then `then`."""
        read = getattr(self, "_read_images", None)
        if read is None:
            read = self._read_images = set()

        def after(_found) -> None:
            read.add(image_id)
            then()

        self.dock.do(self.tr("担当の画像の記録の取得"), lambda b: b.fetch(RecordQuery(image_ids=(image_id,))), after=after, failed=failed, read=True)

    def _read_for(self, rows: list, dialog: OpenWorkDialog) -> None:
        """A shared store: the records of those images read (to count one's own: 手放す only without)."""
        book = self.dock.book
        if book is None or not book.scoped:
            return
        read = getattr(self, "_read_images", None)
        if read is None:
            read = self._read_images = set()
        ids = tuple(x.image_id for x in rows if x.image_id not in read)
        if not ids:
            return

        def after(_found) -> None:
            read.update(ids)
            try:
                dialog.render()
            except RuntimeError:
                pass

        def failed(message: str) -> None:
            try:
                dialog.say(self.tr("記録は取得不可: {m}").format(m=message))
            except RuntimeError:
                pass

        self.dock.do(self.tr("担当の画像の記録の取得"), lambda b: b.fetch(RecordQuery(image_ids=ids)), after=after, failed=failed, read=True)

    def _open_work_act(self, what: str, x, then: Callable[..., None], *args) -> None:
        """What OpenWorkDialog asks: 'check' (点検して完了), 'hand' (to someone), 'release' (手放す), 'open'."""
        dock = self.dock
        bar = dock.assignment_bar
        if what == "check":
            self.check_assignment(x, then=lambda: then(True), cancelled=lambda: then(False))
        elif what == "hand":
            bar.hand_to(x, args[0], then=lambda: then(True), failed=lambda _m: then(False))
        elif what == "release":
            bar.give_back(x, confirm=False, then=lambda: then(True), failed=lambda _m: then(False))
        elif what == "open":
            if not dock.images_part.go_to(x.image_id):
                dock.records_part.open_image(x.image_id, x.image_name, x.image_time)
            then(True)

    def prompt_open_work(self, why: str = START) -> Optional[OpenWorkDialog]:
        """At the start (QGIS closed half way) or back online: one's 担当 not closed, shown once."""
        bar = getattr(self.dock, "assignment_bar", None)
        if bar is None or bar.source is None or not self.dock.isVisible():
            return None
        rows = open_elsewhere(bar.items, bar.user())
        if not rows:
            return None
        return self.ask_open_work(rows, why)

    def assignments_read(self) -> None:
        """The 分担 read: the first time this QGIS, one's 担当 left open are shown (tsudo 2026-12-05)."""
        dock = self.dock
        bar = dock.assignment_bar
        if getattr(self, "_open_work_asked", False) or bar.source is None or not bar.read_at or not dock.isVisible() \
                or getattr(dock, "exercise_store", None) is not None:
            return
        self._open_work_asked = True
        image = dock.book.current if dock.book is not None else None
        rows = [x for x in open_elsewhere(bar.items, bar.user()) if image is None or x.image_id != image.id]
        # (Not in place of a window already asked for: an image closed or left before this first reading came.)
        if rows and self.open_work_dialog() is None:
            self.ask_open_work(rows, START)

    def back_online(self) -> None:
        """The table answers again: the images recorded on offline taken, then their 担当 shown to be closed."""
        bar = getattr(self.dock, "assignment_bar", None)
        if bar is None or not bar.owed or bar.offline():
            return
        bar.take_owed(lambda: QTimer.singleShot(0, lambda: self.prompt_open_work(BACK_ONLINE)))

    # ---- 点検 -----------------------------------------------------------------------

    def check_assignment(self, x, then: Optional[Callable[[], None]] = None,
                         cancelled: Optional[Callable[[], None]] = None, look_only: bool = False) -> Optional[CheckDialog]:
        """
        「点検して完了」: one's work on the 担当's image looked over (its
        records read first for a shared store); nothing found (and nothing
        left unchecked): 完了 at once, no window (tsudo 2026-12-07 「無問題の場合
        確認ダイアログもなしに完了まで」). Something found: the window with it;
        完了 (このまま完了) from it, what was found kept in the audit log; 取消
        leaves it 作業中. `look_only` (「点検のみ」, the 分担 row's right-click):
        the window always, closed by Enter (完了 still on it).
        """
        dock = self.dock
        book, bar = dock.book, dock.assignment_bar
        if x is None or book is None:
            if cancelled:
                cancelled()
            return None
        image_id = x.image_id
        if image_id in self._checking():
            # Pressed again while its records are read or its 完了 written (no window between now): once is enough, and who
            # pressed is told how that one ends (the window of the 担当 not closed waited for good, its buttons off).
            self._check_followers.setdefault(image_id, []).append((then, cancelled))
            return None
        then, cancelled = self._told_too(image_id, then, cancelled)
        self._checking().add(image_id)

        def run(_found=None) -> None:
            self._checking().discard(image_id)
            if dock.book is not book:
                if cancelled:
                    cancelled()
                return
            self.show_check(x, then, cancelled, look_only)

        def not_read(_message: str) -> None:
            self._checking().discard(image_id)
            if cancelled:
                cancelled()

        settings = getattr(getattr(bar, "source", None), "checks", None) or CheckSettings()
        unread = self._moves_unread()
        unread.discard(image_id)
        if book.scoped:
            def read(b):
                b.fetch(RecordQuery(image_ids=(image_id,)))
                b.fetch_areas([image_id])
                b.find_gaps(image_id)  # 画像の欠け: what lies in it is not looked for (read as prepared by do)
                if settings.on(IMPOSSIBLE_MOVE):
                    # ありえない移動: its individuals' records before and after it (not read: said as not checked).
                    try:
                        b.fetch_individuals(image_id)
                    except Exception:  # noqa: BLE001
                        unread.add(image_id)

            dock.say(self.tr("{name} の記録を点検中…").format(name=x.label))
            # (`after` and `failed` are not called once another store is recorded on.)
            dock.do(self.tr("点検する記録の取得"), read, after=run, failed=not_read, read=True,
                    ended=lambda _m: None if dock.book is book else run())
            return None
        dock.prepare_gaps(book)
        book.find_gaps(image_id)
        run()
        return getattr(self, "_check_dialog", None)

    def _moves_unread(self) -> set:
        """The images whose individuals' records before and after could not be read for ありえない移動 (their 点検 says so)."""
        unread = getattr(self, "_moves_not_read", None)
        if unread is None:
            unread = self._moves_not_read = set()
        return unread

    @property
    def _check_followers(self) -> dict:
        """Who pressed 「点検して完了」 for an image while its 点検 was under way: {image id: [(then, cancelled)]}."""
        if getattr(self, "_checks_followed", None) is None:
            self._checks_followed: dict = {}
        return self._checks_followed

    def _told_too(self, image_id: str, then: Optional[Callable[[], None]],
                  cancelled: Optional[Callable[[], None]]) -> tuple[Callable[[], None], Callable[[], None]]:
        """`then` and `cancelled` of a 点検, and with them those of who asked for the same one meanwhile."""
        def ended(at: int, own: Optional[Callable[[], None]]) -> Callable[[], None]:
            def tell() -> None:
                followers = self._check_followers.pop(image_id, [])
                for call in (own, *(f[at] for f in followers)):
                    if call:
                        call()
            return tell

        return ended(0, then), ended(1, cancelled)

    def _checking(self) -> set:
        """The images whose 点検 is under way (records being read, 完了 being written): a second press waits for it."""
        busy = getattr(self, "_checks_running", None)
        if busy is None:
            busy = self._checks_running = set()
        return busy

    def check_result(self, image_id: str, image_name: str = ""):
        """What 点検 finds on one's work on an image, of the records read (core/obs/self_check.py)."""
        dock = self.dock
        book, bar = dock.book, dock.assignment_bar
        names = dock.view_part.my_names()
        open_image = next((e for e in book.images if e.id == image_id), None)
        with book.lock:
            records = list(book.records)
        carried = book.carried_for(image_id) if open_image is not None else None
        matches, unread = dock.ai_part.check_matches(image_id, carried) if carried else ([], "")
        result = check_image(image_id, image_name or (open_image.name if open_image else image_id), records,
                             lambda n: is_mine(n, names), carried=carried, taxonomy=book.kept_taxonomy(),
                             settings=getattr(bar.source, "checks", None) or CheckSettings(), shared=bar.shared,
                             spec_fields=book.spec_fields, matches=matches)
        if unread and any(f.check == UNHANDLED for f in result.findings):
            result.skipped.append(unread)
        if image_id in self._moves_unread():
            result.skipped.append("ありえない移動（個体の前後の記録が未取得）")
        return result

    def show_check(self, x, then: Optional[Callable[[], None]] = None, cancelled: Optional[Callable[[], None]] = None,
                   look_only: bool = False) -> Optional[CheckDialog]:
        """
        The 点検 of `x` done: 完了 at once when nothing was found or left
        unchecked (None returned: no window), else (or `look_only`) its window.
        """
        result = self.check_result(x.image_id, x.image_name)
        old = getattr(self, "_check_dialog", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                pass
        if not look_only and result.clean and not result.skipped:
            # Nothing to look at: straight to 完了 (the 点検 still recorded in the audit log, its line said after).
            self._check_dialog = None
            self.finish_check(x, result, result.summary(), then, cancelled, quiet=True)
            return None
        dialog = CheckDialog(result, self.dock, show=self.show_finding, look_only=look_only)
        self._check_dialog = dialog
        dialog.accepted.connect(lambda: self.pass_check(x, dialog.settled, dialog.note, then, cancelled, look_only))
        dialog.rejected.connect(lambda: cancelled() if cancelled else None)
        dialog.finished.connect(lambda _r: setattr(self, "_check_dialog", None) if getattr(self, "_check_dialog", None) is dialog else None)
        dialog.finished.connect(lambda _r: delete_later(dialog))  # (one for every image otherwise stays with the dock)
        dialog.open()
        if not result.findings:
            self.dock.say(self.tr("{name}: 注意なし").format(name=x.label))
        return dialog

    def pass_check(self, x, result, note: str, then: Optional[Callable[[], None]] = None,
                   cancelled: Optional[Callable[[], None]] = None, look_only: bool = False) -> None:
        """「完了」 pressed in the 点検 window: the AI's matches left in its list recorded as 継続 first, then finish_check."""
        if not result.matches:
            self.finish_check(x, result, note, then, cancelled)
            return
        self._checking().add(x.image_id)

        def go_on() -> None:
            self._checking().discard(x.image_id)
            self.finish_check(x, result, note, then, cancelled)

        def failed(message: str) -> None:
            self._checking().discard(x.image_id)
            self.dock.say(self.tr("{name}: AI の一致の継続を保存できず（担当は作業中のまま）: {m}").format(name=x.label, m=message))
            if cancelled:
                cancelled()

        def again() -> None:
            self._checking().discard(x.image_id)
            self.show_check(x, then, cancelled, look_only)

        self.dock.ai_part.carry_checked(x.image_id, result.matches, go_on, failed, again)

    def finish_check(self, x, result, note: str, then: Optional[Callable[[], None]] = None,
                     cancelled: Optional[Callable[[], None]] = None, quiet: bool = False) -> None:
        """
        完了 after 点検 (`note`: why, with what was found): the 点検 in the
        audit log, one's records 確認待ち and the 地域 in the queue (確認の流れ),
        then the 担当 完了 (done again when it fails). `quiet`: no window was
        shown, so what was done is said in one line on the message bar too.
        """
        dock = self.dock
        bar = dock.assignment_bar
        after_done, gave_up = then, cancelled
        queued_text: list[str] = []
        self._checking().add(x.image_id)

        def cancelled() -> None:
            self._checking().discard(x.image_id)
            if gave_up:
                gave_up()

        def then() -> None:
            self._checking().discard(x.image_id)
            # 完了 recorded: 「クリック記録」 off (管理 ▸ 設定, on unless turned off; tsudo 2026-12-05); what asked for the
            # 完了 (a change on another image, a move) goes on after it.
            stopped = False
            if dock.active and obs_prefs.stop_after_done():
                dock.modes_part.set_active(False)
                stopped = True
            parts = [self.tr("{name}: 注意なしで担当を完了").format(name=x.label) if quiet else
                     self.tr("{name}: 担当を完了").format(name=x.label), *queued_text]
            if stopped:
                parts.append(self.tr("クリック記録を止めた"))
            line = "。".join(parts)
            dock.say(line)
            if quiet:
                try:
                    dock.iface.messageBar().pushSuccess(self.tr("観測記録"), plain_tip(line))
                except Exception:  # noqa: BLE001 (no message bar: the dock's line says it)
                    pass
            if after_done:
                after_done()

        audit.record("assignment", "obs-check", x.label, result="warning" if result.findings else "ok", count=len(result.findings),
                     detail={"image": x.image_id, "findings": [f"{f.label}: {f.text}" for f in result.findings], "note": note,
                             **({"continued": [f"{m.object_id}: {m.text}" for m in result.matches]} if result.matches else {})})
        dock.say(self.tr("{name}: {s}").format(name=x.label, s=result.summary()))
        book = dock.book
        if book is None or book.reviews is None:
            bar.set_status(DONE, x, then=then, failed=lambda _m: cancelled())
            return
        # 確認の流れ: the records 確認待ち and the 地域 in the queue first, the 担当 last (done again when it fails);
        # with them, the 作業中 ones nobody else works on any more (a 担当 handed over: review_flow.taken_over).
        names = dock.view_part.my_names()
        areas_for = self.review_areas_for(book)
        holders = bar.holders_now(x.image_id)
        double_check = self.double_check_reader(book)

        def queued(reviews) -> None:
            texts = []
            if reviews:
                texts.append(self.tr("確認待ちに {n} 件（{w}）").format(n=len(reviews), w="・".join(r.area_name or r.area_id for r in reviews)))
            sure = getattr(reviews, "sure", 0)
            if sure:
                # 観測記録の二重確認 (2026-12-07): no team of the recorder double-checks.
                texts.append(self.tr("確認済み {n} 件（二重確認なし）").format(n=sure))
            for text in texts:
                queued_text.append(text)
                dock.say(self.tr("{name}: {t}").format(name=x.label, t=text))
            bar.set_status(DONE, x, then=then, failed=lambda _m: cancelled())

        def failed(message: str) -> None:
            dock.say(self.tr("{name}: 確認待ちに変更不可（担当は作業中のまま）: {m}").format(name=x.label, m=message))
            if quiet:
                try:
                    dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(self.tr(
                        "{name}: 確認待ちに変更不可（担当は作業中のまま）。もう一度「点検して完了」: {m}").format(name=x.label, m=message)))
                except Exception:  # noqa: BLE001
                    pass
            cancelled()

        dock.do(self.tr("確認待ちにする"), lambda b: b.submit_work(x.image_id, x.image_name, lambda n: is_mine(n, names), note,
                                                            areas_for, holders, double_check()), after=queued, failed=failed,
                ended=lambda _m: None if dock.book is book else cancelled())

    # ---- 観測記録の二重確認 (tsudo 2026-12-07: チームごとのオプトイン) -------------------------------------------------

    #: The teams' 二重確認 kept this long for the hint on 「点検して完了」 (the 完了 itself reads them again).
    DOUBLE_CHECK_S = 600

    def double_check_reader(self, book) -> Optional[Callable[[], Any]]:
        """
        A reading of the teams' 二重確認 (core/request/groups.double_check_of), to call in
        the task of a 完了 or an import (it reads the teams table); kept for
        the hint. None when the records are not reviewed at all.
        """
        dock = self.dock
        if book is None or getattr(book, "reviews", None) is None:
            return None
        from ...core.request.api import double_check_of

        from ...qgis_io import users_io

        client, stores, names = dock.context.esri(), list(dock.context.config.request_stores), dock.view_part.my_names()
        # 主たるチーム (2026-12-09): everyone's from `users` (TBL_USERS), one's own as chosen here.
        people, me, own = getattr(dock.context.config, "users", None), edit_stamp.user_name(), users_io.stored()

        def read():
            dc = double_check_of(client, stores, lambda n: is_mine(n, names), users=people, me=me, own=own)
            self._double_check = (dc, time.time())
            return dc

        return read

    def double_check_hint(self) -> str:
        """
        Where one's records go at 完了, for the hint on 「点検して完了」: 確認待ち
        (and which team double-checks) or 確認済み; "" until known (read in a
        task, the bar told when it is) or when records are not reviewed.
        """
        dock = self.dock
        read = self.double_check_reader(dock.book)
        if read is None:
            return ""
        kept = getattr(self, "_double_check", None)
        if not any(getattr(st, "groups", None) for st in dock.context.config.request_stores):
            kept = (read(), time.time())  # no teams table: nothing to read
        elif (kept is None or time.time() - kept[1] > self.DOUBLE_CHECK_S) and not getattr(self, "_double_check_reading", False):
            self._double_check_reading = True

            def done(_dc) -> None:
                self._double_check_reading = False
                bar = getattr(dock, "assignment_bar", None)
                if bar is not None:
                    bar.render()

            def failed(_m) -> None:
                self._double_check_reading = False

            run_task(self.tr("チームの二重確認の取得"), lambda _task: read(), done, failed)
        if kept is None:
            return ""
        dc = kept[0]
        if dc.teams is None:
            return self.tr("完了すると、自分の記録は確認待ち（ほかの人が確認）")
        me = edit_stamp.user_name()
        by, primary = dc.by(me), dc.primary_of(me)
        if by:
            return self.tr("完了すると、自分の記録は確認待ち（チーム「{t}」が二重確認）").format(t=by)
        if primary:
            return self.tr("完了すると、自分の記録はそのまま確認済み（主たるチーム「{t}」は二重確認なし）").format(t=primary)
        return self.tr("完了すると、自分の記録はそのまま確認済み（自分のチームは二重確認なし）")

    def review_areas_for(self, book) -> Optional[Callable[[list], list]]:
        """
        The named areas a review's 地域 is chosen among (`reviews.areaWhere`
        on the named area layer; from the cache of places), as a function of
        the records' points; None without a named area layer (virtual areas only).
        """
        from dataclasses import replace

        from ...core.named_areas import settings_for

        s = settings_for(self.dock.context.config)
        if s is None or book.reviews is None:
            return None
        source = s.areas
        extra = book.reviews.config.area_where
        if extra:
            source = replace(source, where=f"({source.where}) AND ({extra})" if source.where else extra)
        client = self.dock.context.esri()
        return lambda points: areas_at(client, source, points, None)

    def check_dialog(self) -> Optional[CheckDialog]:
        """The 点検 window open (None when none is)."""
        dialog = getattr(self, "_check_dialog", None)
        try:
            return dialog if dialog is not None and dialog.isVisible() else None
        except RuntimeError:
            return None

    def open_work_dialog(self) -> Optional[OpenWorkDialog]:
        """The window of one's 担当 not closed, when open."""
        dialog = getattr(self, "_open_work", None)
        try:
            return dialog if dialog is not None and dialog.isVisible() else None
        except RuntimeError:
            return None

    def show_finding(self, f) -> None:
        """A finding (or an AI match) chosen in the 点検 window: its record shown (its image, the map on it, its row chosen)."""
        dock = self.dock
        book = dock.book
        if book is None:
            return
        if isinstance(f, AiMatch):
            dock.ai_part.show_match(f)
            return
        record = next((r for r in (book.record(i) for i in f.record_ids) if r is not None), None)
        if f.check == UNHANDLED:
            # A thing of an image before, not recorded in this one: where it was, in this image (not the image it was seen in).
            self.center_on(f.lon, f.lat)
            if record is not None:
                dock.table_part.show_row(f"c:{record.object_id}")
            return
        if record is not None:
            if dock.records_part.go_to_record(record, quiet=True) and book.current is not None:
                here = record.image_id == book.current.id
                dock.table_part.show_row(f"o:{record.id}" if here else f"c:{record.object_id}")
            return
        if f.lon is not None and f.lat is not None:
            self.center_on(f.lon, f.lat)

    def center_on(self, lon: float, lat: float) -> None:
        """The map on a place (longitude / latitude), at the scale it is."""
        dock = self.dock
        transform = from_wgs84(dock.canvas.mapSettings().destinationCrs())
        try:
            dock.canvas.setCenter(transform.transform(lon, lat))
            dock.canvas.refresh()
        except Exception:  # noqa: BLE001 (outside the map's CRS)
            pass

    # ---- the form kept every few seconds (QGIS closed half way) ----------------------------

    def start_backup(self) -> None:
        timer = getattr(self, "_backup_timer", None)
        if timer is None:
            timer = self._backup_timer = QTimer(self.dock)
            timer.setInterval(BACKUP_MS)
            timer.timeout.connect(self.backup_form)
        timer.start()

    def stop_backup(self) -> None:
        timer = getattr(self, "_backup_timer", None)
        if timer is not None:
            timer.stop()
        if getattr(self, "_backed_up", False):
            obs_prefs.set_form_backup(None)
            self._backed_up = False

    def backup_form(self) -> None:
        """The form, when something is typed in it, kept (its store, image, place and what it says)."""
        dock = self.dock
        form_part = dock.form_part
        book, image = dock.book, getattr(form_part, "form_image", None)
        if book is None or form_part.pending is None or image is None or not dock.images_part.typed():
            return
        lon, lat, editing, source = form_part.pending
        values = form_part.form_values()
        obs_prefs.set_form_backup({
            "store": book.store.label, "image": image.id, "imageName": image.name, "imageTime": image.time,
            "satellite": image.satellite, "level": image.level, "lon": lon, "lat": lat, "editing": editing.id if editing else "",
            "editingThing": editing.object_id if editing else "", "source": source.id if source else "",
            "values": {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, "at": int(time.time() * 1000),
            "draft": getattr(form_part, "draft_id", "") or "",
        })
        self._backed_up = True

    def restore_backup(self) -> bool:
        """
        A form kept by a QGIS that closed half way (this store's): made a record
        not saved (保存できなかった観測記録, in 送信待ち), to be opened and saved.
        """
        dock = self.dock
        kept = obs_prefs.form_backup()
        book = dock.book
        if not kept or book is None or kept.get("store") != book.store.label or dock.form_part.pending is not None:
            return False
        obs_prefs.set_form_backup(None)
        image = ObservedImage(str(kept.get("image", "")), str(kept.get("imageName", "")), kept.get("imageTime"),
                              satellite=str(kept.get("satellite", "")), level=str(kept.get("level", "")))
        values = FormValues(**{k: str(v) for k, v in (kept.get("values") or {}).items() if k in FormValues.__dataclass_fields__})
        editing_id, thing, source_id = kept.get("editing") or "", kept.get("editingThing") or "", kept.get("source") or ""
        lon, lat, draft = float(kept.get("lon", 0)), float(kept.get("lat", 0)), kept.get("draft") or None
        reason = self.tr("QGIS が途中で終わったときに入力中だったフォーム")

        def work(b):
            if editing_id and b.record(editing_id) is None and thing:
                b.read_whole([thing])
            editing = b.record(editing_id) if editing_id else None
            if editing_id and editing is None:
                return None
            source = b.record(source_id) if source_id else None
            return b.keep_typed(image, lon, lat, values, editing, source, draft=draft, reason=reason)

        def after(d) -> None:
            dock.drafts_part.render_drafts()
            if d is not None:
                text = self.tr("前回 QGIS が途中で終わったときの入力中のフォームを「保存できなかった観測記録」に保管（送信待ちから開いて保存）")
                dock.say(text)
                dock.iface.messageBar().pushInfo(self.tr("観測記録"), plain_tip(text))

        dock.do(self.tr("入力中だったフォームの保管"), work, after=after)
        return True
