"""
対象物ごと削除 (tsudo 2026-12-16: 「最新の画像を開いて、過去のを消したい…誤ってつけてたやつを、消失じゃなくて、
そのまま消したい 過去の含めて」): a thing recorded by mistake (a rock read as a ship…) taken out with every record of
it, on every image and by everyone, as if it had never been recorded. 消失 says the thing was there and went; this
says it never was. What the question before it says (how many records and images, whose, which are 確認済み or
通報済み, whether they come back) and which records were deleted together (復元 of one offers the rest). Plain Python.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .mine import is_mine
from .model import Observation
from .reviews import is_sure

#: How many things' names the question and the result name (the rest: 「ほか n 件」).
NAMES_SHOWN = 5
#: Records deleted at once carry the same 削除日時; a store may keep it to the second only (an Oracle DATE).
TOGETHER_MS = 1000


@dataclass
class ThingsToRemove:
    """What deleting some things' records takes out (the question before it)."""
    #: The things' names, latest record's name first seen.
    names: list = field(default_factory=list)
    records: int = 0
    images: int = 0
    #: The first and the last 撮像日時 of the records (ms; None when unknown).
    first: Optional[float] = None
    last: Optional[float] = None
    #: Others' records: (記録者, how many), most first.
    others: list = field(default_factory=list)
    #: 確認済み (counted only where the records are reviewed).
    sure: int = 0
    #: 通報済み (in the 通報 log table).
    reported: int = 0
    #: The store deletes for good (no 削除日時 to mark): they can't come back.
    for_good: bool = False


def names_text(names: Sequence[str]) -> str:
    """Things' names for a sentence: 「さざなみ」, 「対象物 3 件（A・B・C）」, past NAMES_SHOWN 「… ほか n 件」."""
    names = [n or "（名前なし）" for n in names]
    if len(names) == 1:
        return f"「{names[0]}」"
    shown = "・".join(names[:NAMES_SHOWN])
    more = f" ほか {len(names) - NAMES_SHOWN} 件" if len(names) > NAMES_SHOWN else ""
    return f"対象物 {len(names)} 件（{shown}{more}）"


def thing_names(records: Iterable[Observation], order: Sequence[str] = ()) -> list[str]:
    """Each thing's name (that of its latest record), in `order` (object ids) and then as first met."""
    latest: dict[str, Observation] = {}
    for o in records:
        was = latest.get(o.object_id)
        if was is None or (o.image_time or 0) >= (was.image_time or 0):
            latest[o.object_id] = o
    ids = [i for i in order if i in latest] + [i for i in latest if i not in order]
    return [latest[i].object_name for i in ids]


def summarize(records: Sequence[Observation], mine: Sequence[str], reviewed: bool = False, reported: Iterable[str] = (),
              for_good: bool = False, order: Sequence[str] = ()) -> ThingsToRemove:
    """
    What deleting `records` (some things' living records, every one) takes out: `mine`, one's own names (記録者・
    編集者); `reviewed`, whether the store keeps 確認済み (else none is counted: an old record's empty state is not one);
    `reported`, the ids in the 通報 log table.
    """
    reported = set(reported)
    times = [o.image_time for o in records if o.image_time is not None]
    by: dict[str, int] = {}
    for o in records:
        if not is_mine(o.recorded_by, mine):
            who = o.recorded_by or "記録者なし"
            by[who] = by.get(who, 0) + 1
    return ThingsToRemove(
        names=thing_names(records, order), records=len(records),
        images=len({o.image_id for o in records if o.image_id}),
        first=min(times) if times else None, last=max(times) if times else None,
        others=sorted(by.items(), key=lambda kv: (-kv[1], kv[0])),
        sure=sum(1 for o in records if is_sure(o)) if reviewed else 0,
        reported=sum(1 for o in records if o.id in reported),
        for_good=for_good,
    )


def question(s: ThingsToRemove, day_text=None) -> str:
    """The question before deleting (言い切り: the buttons are 「削除」 and 「取消」)."""
    period = ""
    if s.first is not None and day_text is not None:
        a, b = day_text(s.first), day_text(s.last)
        period = f"（{a}）" if a == b else f"（{a}〜{b}）"
    lines = [f"{names_text(s.names)}の記録をすべて削除: {s.records} 件・画像 {s.images} 枚{period}",
             "誤って記録した対象物を、いなかったことにする（いたものがいなくなったときは「消失」）"]
    notes = []
    if s.others:
        shown = "・".join(f"{who} {n} 件" for who, n in s.others[:NAMES_SHOWN])
        more = f" ほか {len(s.others) - NAMES_SHOWN} 人" if len(s.others) > NAMES_SHOWN else ""
        notes.append(f"ほかの人の記録を含む: {shown}{more}")
    marks = []
    if s.sure:
        marks.append(f"確認済み {s.sure} 件")
    if s.reported:
        marks.append(f"通報済み {s.reported} 件（通報記録に「削除あり」と表示）")
    if marks:
        notes.append("・".join(marks))
    if notes:
        lines.append("")
        lines.extend(notes)
    lines.append("")
    lines.append("この保存先では完全に消え、復元不可" if s.for_good
                 else "「管理 ▸ 削除済みも表示」で記録の「復元」を押すと、いっしょに削除した記録もまとめて復元可能")
    return "\n".join(lines)


def deleted_together(record: Observation, records: Iterable[Observation]) -> list[Observation]:
    """
    The records of `record`'s thing deleted with it (the same 削除日時, to the second), itself first; [record] when
    it is not deleted or was deleted on its own.
    """
    if record.deleted_at is None:
        return [record]
    rest = [o for o in records if o.id != record.id and o.object_id == record.object_id and o.deleted_at is not None
            and abs(o.deleted_at - record.deleted_at) <= TOGETHER_MS]
    return [record, *sorted(rest, key=lambda o: (o.image_time or 0, o.id))]
