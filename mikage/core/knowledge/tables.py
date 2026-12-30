"""
ナレッジ's tables (docs/admin/esri-tables.md `TBL_KNOWLEDGE…`): the settings file's `knowledge`. All four or none: without one
the feature is not offered (why in the settings' problems). Rows point at each other by the ids MIKAGE gives (`KN-` and 8
letters), at a class by its CLASS_ID and at an individual by its MEMBER_ID.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..setting import setting
from ..sources import EsriSource, esri_source_of
from ..util import is_record

#: The attributes of TBL_KNOWLEDGE by role: what is published now.
DEFAULT_ARTICLE_FIELDS = {
    "id": "KNOWLEDGE_ID", "kind": "KNOWLEDGE_KIND", "title": "TITLE", "summary": "SUMMARY", "body": "BODY", "manager": "MANAGER_USER",
    "firstBy": "FIRST_AUTHOR_USER", "firstAt": "FIRST_WRITTEN_AT", "by": "AUTHOR_USER", "at": "WRITTEN_AT", "reviewMonths": "REVIEW_MONTHS",
    "reviewAt": "REVIEW_AT", "checkedBy": "CHECKED_USER", "checkedAt": "CHECKED_AT", "archived": "ARCHIVED", "revision": "REVISION",
    "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY",
}
#: The attributes of TBL_KNOWLEDGE_LINK by role.
DEFAULT_LINK_FIELDS = {
    "id": "LINK_ID", "article": "KNOWLEDGE_ID", "targetKind": "TARGET_KIND", "target": "TARGET_ID", "name": "TARGET_NAME", "order": "SORT_ORDER",
}
#: The attributes of TBL_KNOWLEDGE_FIGURE by role (the picture itself is the row's attachment).
DEFAULT_FIGURE_FIELDS = {
    "id": "FIGURE_ID", "article": "KNOWLEDGE_ID", "file": "FILE_NAME", "obs": "OBS_ID", "image": "IMAGE_ID", "imageTime": "IMAGE_TIME",
    "satellite": "SATELLITE", "sensorType": "SENSOR_TYPE", "place": "PLACE_NAME", "kind": "KIND", "by": "ADDED_USER", "at": "ADDED_AT",
    "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY",
}
#: The attributes of TBL_KNOWLEDGE_REVISION by role: every version published, and what is being written.
DEFAULT_REVISION_FIELDS = {
    "id": "REVISION_ID", "article": "KNOWLEDGE_ID", "state": "STATE", "revision": "REVISION", "base": "BASE_REVISION", "kind": "KNOWLEDGE_KIND",
    "title": "TITLE", "summary": "SUMMARY", "body": "BODY", "links": "LINKS", "reviewMonths": "REVIEW_MONTHS", "note": "NOTE", "by": "AUTHOR_USER",
    "at": "WRITTEN_AT", "decidedBy": "DECIDED_USER", "decidedAt": "DECIDED_AT", "decidedNote": "DECIDED_NOTE", "securityLevel": "SECURITY_LEVEL",
    "securityCategory": "SECURITY_CATEGORY",
}

#: The keys of `knowledge` → the table's attributes by role (`url`: the articles). tools/arcgis/mikage_schema.py KNOWLEDGE_KEYS
#: says which table each is.
TABLES: dict[str, dict[str, str]] = {
    "url": DEFAULT_ARTICLE_FIELDS, "links": DEFAULT_LINK_FIELDS, "figures": DEFAULT_FIGURE_FIELDS, "revisions": DEFAULT_REVISION_FIELDS,
}
#: The roles a table must have (E704 without).
NEEDED: dict[str, tuple[str, ...]] = {
    "url": ("id", "kind", "title", "summary", "body", "by", "at", "revision"),
    "links": ("id", "article", "targetKind", "target"),
    "figures": ("id", "article", "by", "at"),
    "revisions": ("id", "article", "state", "revision", "base", "kind", "title", "summary", "body", "links", "by", "at"),
}
#: What each table is, in messages.
SAID: dict[str, str] = {"url": "ナレッジの記事", "links": "ナレッジの記事と分類", "figures": "ナレッジの写真", "revisions": "ナレッジの版"}


@dataclass(frozen=True)
class KnowledgeSettings:
    """`knowledge`: the four tables (by the key of `TABLES`)."""
    tables: dict[str, EsriSource] = field(default_factory=dict)


def knowledge_settings_of(value: Any, problems: list[str]) -> Optional[KnowledgeSettings]:
    """
    `knowledge`: `{ "url", "links", "figures", "revisions" }` (each table a URL, or `{ url, fields, where }`; the articles' own
    `fields` and `where` beside `url`); None when a table is missing or cannot be used.
    """
    at = "knowledge"
    if not is_record(value):
        problems.append(f'{at} はナレッジの表の {{ "url", "links", "figures", "revisions" }} で指定（docs/admin/config-file.md）')
        return None
    known = (*TABLES, "fields", "where")
    for k in value:
        if k not in known and k != "token":
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(known)}）")
    missing = [k for k in TABLES if value.get(k) in (None, "", False)]
    if missing:
        problems.append(f"{at} に表の指定なし: {'・'.join(missing)}（ナレッジは 4 個の表がそろうと使用可能）")
        return None
    tables: dict[str, EsriSource] = {}
    for key, defaults in TABLES.items():
        given = {k: v for k, v in value.items() if k in ("url", "fields", "where")} if key == "url" else value[key]
        source = esri_source_of(given, at if key == "url" else f"{at}.{key}", defaults, problems, editable=True)
        if source is not None:
            tables[key] = source
    return KnowledgeSettings(tables) if len(tables) == len(TABLES) else None


class KnowledgeKeys:
    #: `knowledge`: ナレッジ's tables (core/knowledge/tables.py); None: neither the tab nor 「見分け方」.
    knowledge: Optional[KnowledgeSettings] = setting("knowledge", knowledge_settings_of)


__all__ = ["DEFAULT_ARTICLE_FIELDS", "DEFAULT_FIGURE_FIELDS", "DEFAULT_LINK_FIELDS", "DEFAULT_REVISION_FIELDS", "KnowledgeSettings", "NEEDED", "SAID",
           "TABLES", "knowledge_settings_of"]
