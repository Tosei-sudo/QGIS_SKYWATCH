"""
画像を開く処理を裏で: a dock's images over the network opened in a task before its opening goes on (qgis_io/open_ahead.py).

`Openings.ready(asks, again)` is asked before images are opened: True to open them now (all on this PC, or what was asked
for has been read), False when a task reads them first; then `again()` is called and the opening goes on with what was
read. A person chooses among a folder's images in between, on the main thread. Asked again for the same images meanwhile:
opened once, for the newest. `alone` (「前の画像を閉じる」: these replace those before): those still being read are given up,
or a slow one asked for first would open last and close these.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from ..qgis_io.open_ahead import Ahead, Ask, far_ones
from ..qgis_io.tasks import run_task


@dataclass
class _Waiting:
    key: tuple
    again: Callable[[], Any]
    dropped: Optional[Callable[[], None]]
    ahead: Ahead = field(default_factory=Ahead)
    task: Any = None


class Openings:
    """The images a dock has asked for, read in tasks before they are opened."""

    def __init__(self, context, say: Callable[[str], None], choose: Optional[Callable] = None):
        self.context = context
        self.say = say
        #: choose_images of the dock: which of a folder's images (None: all).
        self.choose = choose
        self._waiting: list[_Waiting] = []
        self._going = False

    def ready(self, asks: Sequence[Ask], again: Callable[[], Any], alone: bool = False,
              dropped: Optional[Callable[[], None]] = None) -> bool:
        """See the module. `dropped`: called instead of `again` when the images are given up (cancelled, others opened alone)."""
        if self._going:
            return True
        mappings = self.context.config.path_mappings
        asks = far_ones(asks, mappings)
        key = tuple(Ahead.key(a.record) for a in asks)
        same = next((w for w in self._waiting if w.key == key), None) if asks else None
        if alone:
            for w in [w for w in self._waiting if w is not same]:
                self._drop(w)
        if not asks:
            return True
        if same is not None:
            before, same.again, same.dropped = same.dropped, again, dropped
            if before is not None:
                before()
            return False
        waiting = _Waiting(key, again, dropped)
        self._waiting.append(waiting)
        self._read(waiting, asks, mappings, self.context.known_names())
        return False

    def _read(self, waiting: _Waiting, asks: Sequence[Ask], mappings, names) -> None:
        """Those asked for found and opened in a task; those of a folder's to choose among left for `_found`."""
        ahead = waiting.ahead
        ids = "、".join(dict.fromkeys(a.record.id for a in asks if a.record.id))
        what = "画像の読み込み" + (f"（{ids if len(ids) <= 60 else ids[:60] + '…'}）" if ids else "")
        self.say(f"{what}中…")

        def work(task) -> None:
            ahead.read(asks, mappings, names, self.choose is not None, task.isCanceled, task.progress)
            task.check()

        self._start(waiting, what, work, lambda: self._found(waiting, asks))

    def _found(self, waiting: _Waiting, asks: Sequence[Ask]) -> None:
        """The person's choice among a folder's images, those chosen then opened in a task too."""
        ahead = waiting.ahead
        chosen = []
        for a in asks:
            where = ahead.to_choose(a.record) if a.where is None and self.choose is not None else None
            if where is None:
                continue
            files = self.choose(a.record, list(where.files), where.more) or []
            ahead.choose(a.record, files)
            if not files:
                break  # (cancelled: the opening stops there)
            chosen.append((a.record, where, [f for f in where.files if f in set(files)]))
        if not chosen:
            self._go(waiting)
            return

        def work(task) -> None:
            for record, where, files in chosen:
                task.check()
                ahead.open(record, where, files, task.isCanceled)

        self._start(waiting, "画像の読み込み", work, lambda: self._go(waiting))

    def _start(self, waiting: _Waiting, what: str, work: Callable, then: Callable[[], None]) -> None:
        def done(_result) -> None:
            if waiting in self._waiting:
                then()

        def failed(_message: str) -> None:
            if waiting not in self._waiting:
                return
            if waiting.task is not None and waiting.task.isCanceled():
                self.say("取消")
                self._drop(waiting)
            else:
                self._go(waiting)  # (what was not read is opened as before)

        waiting.task = run_task(what, work, done, failed, made_again=True)

    def _go(self, waiting: _Waiting) -> None:
        self._waiting.remove(waiting)
        self.say("")
        self._going = True
        try:
            with waiting.ahead.used():
                waiting.again()
        finally:
            self._going = False

    def _drop(self, waiting: _Waiting) -> None:
        self._waiting.remove(waiting)
        if waiting.task is not None:
            waiting.task.cancel()
        if waiting.dropped is not None:
            waiting.dropped()
