"""
承認してから公開 of 統合データ分析's dashboards (tsudo 2026-12-23, cards 「全部作る」
and 「編集できる人（申請者以外）」; the design
https://claude.ai/artifact/J469Dej9vEuZqoPGHdf8qW): what everyone sees changes
only when somebody else has looked at it.

* 公開の仕方 (PUBLISH_MODE) is the dashboard's own: empty, a save is what
  everyone sees; REVIEW, a save goes to its 確認用.
* The 確認用 is a row of TBL_DASHBOARD too, one of a dashboard at the most, its
  id the dashboard's with `DR-` for `DB-` (so two people cannot make two, and
  its link is known before it is there). It is never listed by itself, and who
  may do what with it is what they may do with the dashboard (its own OWNER_USER
  is who made it).
* 「公開を申請」 (ASKED_BY, ASKED_AT, REVIEW_NOTE) by whoever may edit;
  「承認して公開」 or 「差し戻し」 (RETURNED_BY, RETURNED_AT, the reason in
  REVIEW_NOTE) by anyone else who may. A save of the 確認用 after the 申請 takes
  the 申請 back: what is approved is what was looked at.
* Publishing writes the 確認用 over the dashboard (the same id and link, one new
  version in 変更履歴 with 承認した人) and deletes the 確認用. The 作成者 alone may
  publish without it (変更履歴 says so); an older published version comes back
  at once, without it.
* MIKAGE keeps these rules (the page writes only through it), not the table's
  rights on the server.

Plain Python: the words, the ids and the rules; core/dashboards.py reads and
writes the rows.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from .dashboard_sharing import EDIT, OWNER
from .dashboard_text import DashboardError, plain_text, same_user, text_of, time_of

#: PUBLISH_MODE of a dashboard published after 承認 (empty: every save is).
REVIEW = "REVIEW"
#: What the ids of a dashboard and of its 確認用 begin with.
PUBLISHED_ID, DRAFT_ID = "DB-", "DR-"
#: The roles of TBL_DASHBOARD's attributes that this needs, all of them (a table without: no 公開の仕方 to choose).
ROLES = ("mode", "askedBy", "askedAt", "returnedBy", "returnedAt", "note")
#: The longest message of a 申請 and reason of a 差し戻し.
NOTE_MAX = 1000
#: What 変更履歴 says of a version its 作成者 published alone.
ALONE = "承認なしで公開"


def draft_id(dashboard_id: str) -> str:
    """The id of a dashboard's 確認用 ("": a dashboard whose id is not of MIKAGE's making has none)."""
    return DRAFT_ID + dashboard_id[len(PUBLISHED_ID):] if dashboard_id.startswith(PUBLISHED_ID) else ""


def original_id(dashboard_id: str) -> str:
    """The id of the dashboard whose 確認用 this is ("": not a 確認用)."""
    return PUBLISHED_ID + dashboard_id[len(DRAFT_ID):] if dashboard_id.startswith(DRAFT_ID) else ""


@dataclass(frozen=True)
class Asked:
    """The 申請 of a 確認用 (none: `by` is empty)."""
    by: str = ""
    at: Optional[int] = None
    note: str = ""
    returned_by: str = ""
    returned_at: Optional[int] = None

    @property
    def state(self) -> str:
        """`asked` (申請中), `returned` (差し戻し) or ""."""
        return "returned" if self.returned_by else "asked" if self.by else ""

    def value(self) -> Optional[dict[str, Any]]:
        """As the page reads it (None: no 申請)."""
        if not self.state:
            return None
        return {"state": self.state, "by": self.by, "at": self.at, "note": self.note, "returnedBy": self.returned_by, "returnedAt": self.returned_at}


def asked_of(get: Callable[[str], Any]) -> Asked:
    """The 申請 in a row (`get`: a role's value)."""
    return Asked(text_of(get("askedBy")), time_of(get("askedAt")), text_of(get("note")), text_of(get("returnedBy")), time_of(get("returnedAt")))


#: The attributes of a 確認用 with no 申請.
NOT_ASKED = {"askedBy": None, "askedAt": None, "returnedBy": None, "returnedAt": None, "note": None}
#: With E302: the 確認用 somebody works on has been published, or deleted, by somebody else.
NO_DRAFT = "確認用なし（公開済みか、削除済み）"


def note_of(value: Any, strict: bool = False) -> Optional[str]:
    """A 申請's message or a 差し戻し's reason as the table keeps it."""
    return plain_text(text_of(value), strict)[:NOTE_MAX] or None


def mode_of(value: Any) -> Optional[str]:
    """公開の仕方 as the page asks for it → PUBLISH_MODE."""
    if value not in ("", "review"):
        raise DashboardError("公開の仕方の指定に誤り")
    return REVIEW if value else None


def approver(role: str, user: str, asked: Asked) -> str:
    """Why this person may not approve (or send back) the 申請 ("": they may)."""
    if asked.state != "asked":
        return "公開の申請なし（取り消したか、申請のあとに編集された）"
    if role not in (OWNER, EDIT):
        return "承認・差し戻しは「編集できる」人のみ可能"
    if same_user(asked.by, user):
        return "自分の申請は承認・差し戻し不可。ほかの「編集できる」人に依頼"
    return ""


__all__ = ["ALONE", "Asked", "DRAFT_ID", "NOT_ASKED", "NO_DRAFT", "REVIEW", "ROLES", "approver", "asked_of", "draft_id", "mode_of", "note_of", "original_id"]
