"""
入力「引き継ぎメモ」 (core/obs/handover.py; QGIS: 観測記録 ▸ 「分担と引き継ぎ…」
の「引き継ぎメモ」, ui/handover_dialog.py): the last memo kept, the period
(from where it ended, else the shift's length back), a 申し送り; 「作成」
reads what goes in (core/handover_parts.py: the records, the 通報 sent, the
open requests, the assignments) and writes the memo, edited on the page
before 「保存」 (the table, and the settings' file) — the page copies it.
"""
from __future__ import annotations

from typing import Any

from .. import audit, classification, errors
from ..handover_parts import gather
from ..obs.api import HOUR_MS, HandoverData, handover_level as level_of, handover_text, handover_write_file, keep_memo, last_memo
from .common import Ask, InputError, field_of, text, typed, whole, wrote

LABEL = "引き継ぎメモ"
FEATURE = "引き継ぎメモ…"
DAY_MS = 86_400_000
#: The memo's length at most (as typed on the page).
MOST = 200_000


def _settings(ask: Ask):
    s = getattr(ask.config(), "handover", None)
    if s is None:
        raise InputError("設定ファイルに handover なし（管理者に連絡）")
    return s


def state(ask: Ask) -> dict[str, Any]:
    s = _settings(ask)
    return {"table": s.table is not None, "file": s.file is not None, "hours": s.hours, "canSave": ask.env.allows(FEATURE)}


def last(ask: Ask, _body: Any) -> dict[str, Any]:
    """The last memo kept (30 days back) and the period of the next: from where it ended (else the shift's length back) to now."""
    s = _settings(ask)
    now = ask.now
    memo = last_memo(ask.client(), s.table, None, now - 30 * DAY_MS) if s.table is not None else None
    start = memo.end if memo is not None and memo.end is not None and memo.end < now else int(now - s.hours * HOUR_MS)
    return {"last": None if memo is None else {"text": memo.text.replace("\r\n", "\n"), "memo": memo.memo, "by": memo.written_by,
                                              "at": memo.written_at, "start": memo.start, "end": memo.end},
            "start": start, "end": now, "table": s.table is not None}


def _period(body: Any) -> tuple[int, int]:
    start, end = whole(field_of(body, "start")), whole(field_of(body, "end"))
    if start is None or end is None:
        raise InputError("期間なし（始まりと終わり）")
    if end <= start:
        raise InputError("期間の終わりが始まりより前")
    return start, end


def make(ask: Ask, body: Any) -> dict[str, Any]:
    """「作成」 ({start, end, memo}): the memo of the period (and why a part could not be read)."""
    s = _settings(ask)
    ask.need(FEATURE, "引き継ぎメモ")
    start, end = _period(body)
    config, client = ask.config(), ask.client()
    data = HandoverData(start=start, end=end, now=ask.now, user=ask.env.user(), memo=typed(field_of(body, "memo"), "申し送り", 20_000))
    book = ask.env.book()

    def work(b) -> str:
        data.records = list(b.records) if b is not None else []
        data.images = [(i.id, i.name) for i in b.images] if b is not None else []
        data.levels = [i.level for i in b.images] if b is not None else []
        gather(data, b, config, client)
        return handover_text(data, s)

    memo = ask.env.run("引き継ぎメモの作成", work, read=True) if book is not None else work(None)
    return {"text": memo.replace("\r\n", "\n"), "problems": list(data.problems), "records": book is not None,
            "level": getattr(level_of(data), "value", "")}


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """「保存」 ({text, memo, start, end, level}: the `level` 「作成」 said, 機密区分): kept in the table (and the settings' file); what was cut to fit the table."""
    s = _settings(ask)
    ask.need(FEATURE, "引き継ぎメモの保存")
    user = ask.user()
    start, end = _period(body)
    shown = typed(field_of(body, "text"), "引き継ぎメモ", MOST)
    if not shown:
        raise InputError("メモなし（「作成」で作る）")
    memo_text = shown.replace("\r\n", "\n").replace("\n", s.newline)
    # Pressed again after an answer lost on the way: the memo of that press (its moment, in whole seconds as the table keeps it), its file written once and its row added once.
    went = ask.made(lambda: {"now": ask.now // 1000 * 1000, "file": ("", False)})
    data = HandoverData(start=start, end=end, now=went["now"], user=user, memo=typed(field_of(body, "memo"), "申し送り", 20_000))
    book = ask.env.book()
    if book is not None:
        data.records, data.levels = list(book.records), [i.level for i in book.images]
    data.levels = [*data.levels, text((body or {}).get("level"), 400)]
    level = level_of(data)
    said, cut, path = [], [], ""
    if s.file is not None:
        try:
            path, replaced = went["file"]
            if not path:
                path, replaced = went["file"] = handover_write_file(memo_text, s, data.now, level=level)
                audit.record("export", "handover-memo", path, detail=classification.detail(level), file=path)
            said.append(f"ファイル {path}")
            if replaced:
                said.append(f"{s.file.encoding} で書き込み不可の文字を ? に置き換え")
        except (OSError, ValueError) as error:
            reason, detail = errors.describe(error)
            said.append(f"ファイルの書き込みに失敗: {reason}")
            audit.error("file-save", getattr(error, "filename", None) or "", reason, detail={"what": "handover-memo", "said": detail})
    if s.table is not None:
        last = last_memo(ask.client(), s.table, None, data.now) if ask.again else None
        if last is None or (last.written_at, last.written_by) != (data.now, user):
            cut = keep_memo(ask.client(), s.table, memo_text, data)
        said.insert(0, "引き継ぎメモの表に保存" + (f"（長すぎるため切り詰め: {'・'.join(cut)}。全文はコピー・ファイルに）" if cut else ""))
    elif not path:
        raise InputError("引き継ぎメモの保存先が未設定（管理者に連絡: handover.table）［E703］")
    return {"ok": True, "message": "・".join(said), "cut": cut, "file": path, "wrote": wrote(s.table)}


ROUTES = {("POST", "/last"): last, ("POST", "/make"): make, ("POST", "/save"): save}
