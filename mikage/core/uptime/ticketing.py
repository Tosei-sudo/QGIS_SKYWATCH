"""
稼働の確認's tickets (tsudo 2026-12-30: 「3 段階とも作る」), in the project of 「不具合・要望の連絡」 (`tickets.feedbackProject`): one of
each 出来事 of 停止, and a comment in it when that is over. Nobody's ticket is finished by itself: why it stopped is for a
person to write.

- They are written when the tickets' table can be: what stopped with ArcGIS gets its ticket after ArcGIS is back.
- None of 注意, of what stops and is back during 「知らせを止める」, and of the planned work itself.
- 開発者グループ was mailed of the stop: its ticket makes no 通知 as well, but where no mail went.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from .. import edit_stamp
from ..esri import EsriClient, EsriError
from ..tickets.api import TicketDesk, TicketError, put_ticket, say_in_ticket
from ..time_display import text as shown_time
from .letters import TOLD_FOR
from .states import STOP, Incident, lasted

KIND, PRIORITY, LABEL, SCREEN = "不具合", "HIGH", "稼働状況", "ログ分析の「稼働状況」"


def due(incidents: Iterable[Incident], now: int, muted: bool) -> list[tuple[str, Incident]]:
    """What is to be written: `new` (its ticket) and `back` (it is over, in the ticket it has)."""
    out = []
    for i in incidents:
        if i["level"] != STOP:
            continue
        if i.get("ticket"):
            if i["to"] is not None and not i.get("ticketBack"):
                out.append(("back", i))
        elif not i["quiet"] and (now - i["to"] <= TOLD_FOR if i["to"] is not None else not muted):
            out.append(("new", i))
    return out


def _at(ms: float) -> str:
    return shown_time(ms, "%Y-%m-%d %H:%M")


def _span(i: Incident) -> str:
    return f"{_at(i['from'])} から {_at(i['to'])} まで（{lasted(i['to'] - i['from'])}）"


def body_of(i: Incident, pc: str, where: str) -> str:
    """What its ticket says."""
    parts = [("停止していた時間", _span(i)) if i["to"] is not None else ("始まり", _at(i["from"])),
             ("分かったこと", i["why"]), ("影響", i["affects"]), ("確かめること", i["hints"]),
             ("止まった対象", "\n".join(f"- {t['name']}" for t in i["targets"]) if len(i["targets"]) > 1 else "")]
    said = [f"{name}\n{text}" for name, text in parts if text]
    return "\n\n".join([*said, f"出来事の ID: {i['id']}\n確認した PC: {pc}\nくわしい記録: {where}",
                        "このチケットは稼働の確認が作成。原因と対応を書いて、完了にする。"])


def back_of(i: Incident) -> str:
    """What is said in it when the 出来事 is over."""
    if i.get("gone"):
        return f"確認の対象から外れたため、この停止の確認は終了（{_at(i['to'])}）。"
    return f"復旧。停止していた時間: {_span(i)}\n原因と対応を書いて、このチケットを完了にする。"


def file_tickets(incidents: Iterable[Incident], client: EsriClient, config: Any, now: int, muted: bool, pc: str, where: str,
                 save: Callable[[], None], cancelled: Callable[[], bool] = lambda: False) -> tuple[int, Optional[str]]:
    """The tickets and comments due, written; how many, and why it stopped ("the next run goes on"). `save` after each."""
    done, project = 0, config.tickets.feedback_project
    waiting = due(incidents, now, muted)
    if not waiting:
        return 0, None
    try:
        desk = TicketDesk(client, config, edit_stamp.user_name(), developer=True)
        for what, i in waiting:
            if cancelled():
                break
            if what == "back":
                say_in_ticket(desk, project, i["id"], "back", back_of(i))
                i["ticketBack"] = now
            else:
                mail = i["mail"]
                ticket = put_ticket(desk, project, i["id"], {
                    "title": f"停止: {i['title']}", "body": body_of(i, pc, where), "priority": PRIORITY, "labels": [LABEL],
                    "context": {"screen": SCREEN, "error": i["title"], "detail": i["why"]}}, KIND, told=not (mail["stop"] or mail["back"]))
                i.update(ticket=ticket["no"], ticketBack=now if i["to"] is not None else None)
            done += 1
            save()
    except (EsriError, TicketError) as error:
        return done, str(error)
    return done, None


__all__ = ["back_of", "body_of", "due", "file_tickets"]
