"""
チケット管理's tables (tsudo 2026-12-27: 「チケット管理機能が欲しいです」「プロジェクト単位にした上で…」, stages 1–3 for the
deploy of 12-28; the design https://claude.ai/artifact/Xhu69FoG78xMLY31BkF9PC): the settings file's `tickets`, the ten
tables of tickets (docs/admin/esri-tables.md `TBL_TICKET…`) and `feedbackProject`, the project the dock
「不具合・要望の連絡」 (everyone's) writes to.

All ten tables or none: without one the feature is not offered (why in the settings' problems). Rows point at each
other by the ids MIKAGE gives (`TK-` and 8 letters), never by the number people read (TICKET_NO, `TKT-000001`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..setting import setting
from ..sources import EsriSource, esri_source_of
from ..util import is_record

#: The attributes of TBL_TICKET by role.
DEFAULT_TICKET_FIELDS = {
    "id": "TICKET_ID", "no": "TICKET_NO", "project": "PROJECT_ID", "title": "TITLE", "body": "BODY", "kind": "KIND_ID", "state": "STATE_ID",
    "stateClass": "STATE_CLASS", "priority": "PRIORITY", "impact": "IMPACT", "assignee": "ASSIGNEE_USER", "reporter": "REPORTER_USER",
    "reportedAt": "REPORTED_AT", "part": "PART_ID", "labels": "LABELS", "start": "START_AT", "due": "DUE_AT", "foundVersion": "FOUND_VERSION",
    "fixedVersion": "FIXED_VERSION", "parent": "PARENT_TICKET_ID", "sprint": "SPRINT_ID", "release": "RELEASE_ID", "estimate": "ESTIMATE_HOURS",
    "spent": "SPENT_HOURS", "rank": "RANK_ORDER", "responseDue": "RESPONSE_DUE_AT", "respondedAt": "RESPONDED_AT", "resolveDue": "RESOLVE_DUE_AT",
    "closedAt": "CLOSED_AT", "pausedAt": "PAUSED_AT", "pausedMinutes": "PAUSED_MIN", "approval": "APPROVAL_STATE", "errorCode": "ERROR_CODE",
    "errorKey": "ERROR_KEY", "sameCount": "SAME_COUNT", "context": "CONTEXT_INFO", "custom": "CUSTOM_VALUES", "activityAt": "ACTIVITY_AT",
    "revision": "REVISION", "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY",
}
#: The attributes of TBL_TICKET_PROJECT by role.
DEFAULT_PROJECT_FIELDS = {
    "id": "PROJECT_ID", "name": "PROJECT_NAME", "description": "DESCRIPTION", "color": "COLOR_CODE", "template": "TEMPLATE_KIND",
    "createAll": "CREATE_ALL", "createTeams": "CREATE_TEAM_IDS", "workAll": "WORK_ALL", "workTeams": "WORK_TEAM_IDS", "viewMode": "VIEW_MODE",
    "managers": "MANAGER_USERS", "owner": "OWNER_USER", "maxLevel": "SECURITY_LEVEL_MAX", "archived": "ARCHIVED", "order": "SORT_ORDER",
    "revision": "REVISION",
}
#: The attributes of TBL_TICKET_OPTION by role.
DEFAULT_OPTION_FIELDS = {
    "id": "OPTION_ID", "project": "PROJECT_ID", "type": "OPTION_TYPE", "name": "OPTION_NAME", "color": "COLOR_CODE", "order": "SORT_ORDER",
    "stateClass": "STATE_CLASS", "limit": "ITEM_LIMIT", "pauses": "PAUSES_CLOCK", "active": "ACTIVE",
}
#: The attributes of TBL_TICKET_COMMENT by role.
DEFAULT_COMMENT_FIELDS = {
    "id": "COMMENT_ID", "ticket": "TICKET_ID", "project": "PROJECT_ID", "body": "BODY", "author": "AUTHOR_USER", "at": "COMMENTED_AT",
    "editedAt": "EDITED_AT", "mentions": "MENTIONS", "files": "ATTACHMENT_IDS",
}
#: The attributes of TBL_TICKET_CHANGE by role.
DEFAULT_CHANGE_FIELDS = {
    "id": "CHANGE_ID", "ticket": "TICKET_ID", "project": "PROJECT_ID", "action": "ACTION", "actor": "ACTOR_USER", "at": "ACTED_AT",
    "fromState": "FROM_STATE_ID", "toState": "TO_STATE_ID", "changes": "CHANGES", "note": "NOTE",
}
#: The attributes of TBL_TICKET_LINK by role.
DEFAULT_LINK_FIELDS = {
    "id": "LINK_ID", "ticket": "TICKET_ID", "type": "LINK_TYPE", "to": "TO_TICKET_ID", "itemKind": "ITEM_KIND", "itemId": "ITEM_ID",
    "itemName": "ITEM_NAME", "user": "LINKED_USER", "at": "LINKED_AT",
}
#: The attributes of TBL_TICKET_WATCH by role.
DEFAULT_WATCH_FIELDS = {
    "id": "WATCH_ID", "ticket": "TICKET_ID", "user": "USER_NAME", "watching": "WATCHING", "same": "SAME_ERROR", "readAt": "READ_AT",
}
#: The attributes of TBL_TICKET_WORK by role.
DEFAULT_WORK_FIELDS = {
    "id": "WORK_ID", "ticket": "TICKET_ID", "project": "PROJECT_ID", "user": "USER_NAME", "at": "WORKED_AT", "hours": "WORK_HOURS",
    "note": "NOTE",
}
#: The attributes of TBL_TICKET_PLAN by role.
DEFAULT_PLAN_FIELDS = {
    "id": "PLAN_ID", "project": "PROJECT_ID", "type": "PLAN_TYPE", "name": "PLAN_NAME", "goal": "GOAL", "start": "START_AT", "end": "END_AT",
    "status": "STATUS", "notes": "RELEASE_NOTE", "order": "SORT_ORDER",
}
#: The attributes of TBL_TICKET_SETTING by role.
DEFAULT_SETTING_FIELDS = {
    "id": "SETTING_ID", "project": "PROJECT_ID", "type": "SETTING_TYPE", "name": "SETTING_NAME", "owner": "OWNER_USER", "shared": "SHARED",
    "active": "ACTIVE", "body": "DEFINITION", "ranAt": "LAST_RUN_AT", "order": "SORT_ORDER", "revision": "REVISION",
}

#: The keys of `tickets` → the table's attributes by role (`url`: the tickets themselves). tools/arcgis/mikage_schema.py
#: TICKET_KEYS says which table each is.
TABLES: dict[str, dict[str, str]] = {
    "url": DEFAULT_TICKET_FIELDS, "projects": DEFAULT_PROJECT_FIELDS, "options": DEFAULT_OPTION_FIELDS, "comments": DEFAULT_COMMENT_FIELDS,
    "changes": DEFAULT_CHANGE_FIELDS, "links": DEFAULT_LINK_FIELDS, "watches": DEFAULT_WATCH_FIELDS, "works": DEFAULT_WORK_FIELDS,
    "plans": DEFAULT_PLAN_FIELDS, "settings": DEFAULT_SETTING_FIELDS,
}
#: The roles a table must have (E704 without).
NEEDED: dict[str, tuple[str, ...]] = {
    "url": ("id", "no", "project", "title", "state", "stateClass", "reporter", "reportedAt", "activityAt", "revision"),
    "projects": ("id", "name", "createAll", "createTeams", "viewMode", "managers", "revision"),
    "options": ("id", "project", "type", "name", "stateClass"),
    "comments": ("id", "ticket", "body", "author", "at"),
    "changes": ("id", "ticket", "action", "actor", "at", "changes"),
    "links": ("id", "ticket", "type"),
    "watches": ("id", "ticket", "user", "watching", "readAt"),
    "works": ("id", "ticket", "user", "hours"),
    "plans": ("id", "project", "type", "name"),
    "settings": ("id", "project", "type", "body"),
}
#: What each table is, in messages.
SAID: dict[str, str] = {
    "url": "チケット", "projects": "チケットのプロジェクト", "options": "チケットの状態・種類・部品", "comments": "チケットのコメント",
    "changes": "チケットの変更の記録", "links": "チケットのつながり", "watches": "チケットのウォッチ", "works": "チケットの作業時間",
    "plans": "スプリント・リリース", "settings": "チケットの設定",
}


@dataclass(frozen=True)
class TicketSettings:
    """`tickets`: the ten tables (by the key of `TABLES`), and the project of 「不具合・要望の連絡」 ("": the dock is not offered)."""
    tables: dict[str, EsriSource] = field(default_factory=dict)
    feedback_project: str = ""


def tickets_settings_of(value: Any, problems: list[str]) -> Optional[TicketSettings]:
    """
    `tickets`: `{ "url", "projects", "options", … , "feedbackProject" }` (each table a URL, or `{ url, fields, where }`;
    the tickets' own `fields` and `where` beside `url`); None when a table is missing or cannot be used.
    """
    at = "tickets"
    if not is_record(value):
        problems.append(f'{at} はチケット管理の表の {{ "url", "projects", … }} で指定（docs/admin/config-file.md）')
        return None
    known = (*TABLES, "fields", "where", "feedbackProject")
    for k in value:
        if k not in known and k != "token":
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(known)}）")
    tables: dict[str, EsriSource] = {}
    missing = [k for k in TABLES if value.get(k) in (None, "", False)]
    if missing:
        problems.append(f"{at} に表の指定なし: {'・'.join(missing)}（チケット管理は 10 個の表がそろうと使用可能）")
    for key, defaults in TABLES.items():
        if key in missing:
            continue
        given = {k: v for k, v in value.items() if k in ("url", "fields", "where")} if key == "url" else value[key]
        source = esri_source_of(given, at if key == "url" else f"{at}.{key}", defaults, problems, editable=True)
        if source is not None:
            tables[key] = source
    project = value.get("feedbackProject")
    if project not in (None, "") and not isinstance(project, str):
        problems.append(f"{at}.feedbackProject はプロジェクト ID（TP-…）の文字列で指定")
        project = ""
    return TicketSettings(tables, (project or "").strip()) if len(tables) == len(TABLES) else None


class TicketKeys:
    #: `tickets`: チケット管理's tables and 「不具合・要望の連絡」's project (core/tickets/tables.py); None: neither the tab nor the dock.
    tickets: Optional[TicketSettings] = setting("tickets", tickets_settings_of)


__all__ = ["NEEDED", "SAID", "TABLES", "TicketSettings", "tickets_settings_of", *(f"DEFAULT_{n}_FIELDS" for n in (  # noqa: PLE0604
    "TICKET", "PROJECT", "OPTION", "COMMENT", "CHANGE", "LINK", "WATCH", "WORK", "PLAN", "SETTING"))]
