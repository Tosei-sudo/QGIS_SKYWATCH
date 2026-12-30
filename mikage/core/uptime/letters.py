"""
稼働の確認's mails, to 開発者グループ alone: 停止 at once and its recovery, one each an 出来事 (`due`), and 朝のまとめ of a weekday
(`summary`). They go by SMTP straight (core/notice_mail.py), not through TBL_NOTICE: that cannot be written while ArcGIS is
down. What a tool's log says is not in them (it may name files): the page shows it.
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable, Mapping, Sequence

from ..notice_mail import Letter
from ..notice_post import END
from ..time_display import JST
from .states import DAY, GROUPS, NONE, NOTE, OK, STOP, WORDS, WORK, Incident, Item, lasted, ongoing
from .things import clock

#: A stop that was over before its mail could be sent is told of for this long.
TOLD_FOR = DAY
WEEK = "月火水木金土日"
#: The 出来事 of a summary, at most.
MOST = 20


def _jst(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, JST)


def _day(ms: float) -> str:
    d = _jst(ms)
    return f"{d.month}/{d.day}（{WEEK[d.weekday()]}）"


def due(incidents: Iterable[Incident], now: int, muted: bool) -> list[tuple[str, Incident]]:
    """The mails to send: `stop` (it has stopped), `back` (it is back) and `both` (it is back, and nobody was told it had stopped)."""
    out = []
    for i in incidents:
        if i["level"] != STOP or i["quiet"]:
            continue
        if i["to"] is None:
            if not i["mail"]["stop"] and not muted:
                out.append(("stop", i))
        elif not i["mail"]["back"]:
            if i["mail"]["stop"]:
                out.append(("back", i))
            elif now - i["to"] <= TOLD_FOR:
                out.append(("both", i))
    return out


def _lines(*parts: tuple[str, str]) -> list[str]:
    return [f"{name}: {text}" for name, text in ((n, t.replace("\n", "\n  ")) for n, t in parts) if text]


def letter(kind: str, incident: Incident, to: Sequence[str], now: int, pc: str, where: str) -> Letter:
    """The mail of an 出来事. `pc`: the one that looks, `where`: where to read more."""
    lines = [incident["title"], ""]
    if kind == "stop":
        subject = f"[MIKAGE] 停止: {incident['title']}"
        lines += _lines(("始まり", clock(incident["from"], now)), ("分かったこと", incident["why"]), ("影響", incident["affects"]), ("確かめること", incident["hints"]))
        if len(incident["targets"]) > 1:
            lines += ["", f"止まった対象 {len(incident['targets'])} 件:", *(f"- {t['name']}" for t in incident["targets"])]
        lines += ["", "戻ったら、もう 1 通送ります。同じ停止では重ねて送りません。"]
    else:
        subject = f"[MIKAGE] {'復旧' if kind == 'back' else '停止して復旧'}: {incident['title']}"
        lines += _lines(("停止していた時間", f"{clock(incident['from'], now)} から {clock(incident['to'], now)} まで（{lasted(incident['to'] - incident['from'])}）"),
                        ("分かったこと", incident["why"] if kind == "both" else ""))
    if incident.get("ticket"):
        lines += _lines(("チケット", f"{incident['ticket']}（原因と対応を書いて完了にする）"))
    lines += ["", f"出来事の ID: {incident['id']}", f"確認した PC: {pc}", f"くわしい記録: {where}", "", END]
    return Letter(tuple(to), subject, "\n".join(lines) + "\n")


def counts(items: Iterable[Item]) -> dict[str, int]:
    out = {STOP: 0, NOTE: 0, OK: 0, NONE: 0}
    for i in items:
        out[i["level"]] += 1
    return out


def summary_due(now: int, summary_at: int, last_day: str) -> bool:
    """Whether 朝のまとめ is sent now: a weekday, its time come, not sent yet that day."""
    d = _jst(now)
    return d.weekday() < 5 and d.hour * 60 + d.minute >= summary_at and f"{d:%Y%m%d}" != last_day


def _shown(i: Item, now: int) -> str:
    """A 対象 that is not right, in a line or more."""
    why = f"\n{i['why']}".replace("\n", "\n  ") if i["why"] else ""
    return f"- {GROUPS[i['group']]}・{i['name']}: {i['value']}（{clock(i['since'], now)} から）{why}"


def _past(i: Incident, now: int) -> str:
    """An 出来事 in a line."""
    how = "続いている" if i["to"] is None else lasted(i["to"] - i["from"]) + ("で復旧" if i["level"] == STOP else "")
    return f"- {clock(i['from'], now)} {WORDS[i['level']]} {i['title']}（{how}）"


def summary(items: Mapping[str, Item], incidents: Sequence[Incident], since: int, to: Sequence[str], now: int, pc: str, where: str,
            muted: str = "") -> Letter:
    """朝のまとめ: what is not right now, and the 出来事 since the last one (`since`)."""
    n = counts(items.values())
    lines = [f"{_day(now)} {_jst(now):%H:%M} の稼働状況です。", "", f"停止 {n[STOP]}・注意 {n[NOTE]}・正常 {n[OK]}" + (f"・判定なし {n[NONE]}" if n[NONE] else "")]
    if muted:
        lines += [f"知らせは {muted} まで止めています。"]
    for level in (STOP, NOTE):
        shown = [i for i in items.values() if i["level"] == level]
        if shown:
            lines += ["", f"■ {WORDS[level]}"]
            lines += [_shown(i, now) for group in GROUPS for i in shown if i["group"] == group]
    past = [i for i in incidents if i["level"] in (STOP, WORK) and (i["to"] or now) >= since]
    if past:
        lines += ["", "■ 前のまとめからの出来事"]
        lines += [_past(i, now) for i in past[-MOST:]]
        if len(past) > MOST:
            lines.append(f"  ほか {len(past) - MOST} 件")
    if not n[STOP] and not n[NOTE] and not past:
        lines += ["", "問題はありません。"]
    lines += ["", f"確認した PC: {pc}", f"くわしい記録: {where}", "",
              "このまとめは、異常がなくても平日の朝に送ります。届かない朝は、確認する PC かそのタスクが止まっています。", END]
    head = f"停止 {n[STOP]}・注意 {n[NOTE]}" if n[STOP] or n[NOTE] else "異常なし"
    return Letter(tuple(to), f"[MIKAGE] 稼働状況 {_day(now)}: {head}", "\n".join(lines) + "\n")


__all__ = ["counts", "due", "letter", "ongoing", "summary", "summary_due"]
