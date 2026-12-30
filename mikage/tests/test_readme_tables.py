"""「Esri 側のテーブル定義」 (docs/admin/esri-tables.md, split out of the README 2026-11-20) against the code: every default attribute name, the naming rule, and the links."""
from __future__ import annotations

import os
import re
import unicodedata

from mikage.core import area_lists, buildings, edit_stamp, events, feature_use, interests, organizations, reference_info
from mikage.core.geo_fix import DEFAULT_FIX_FIELDS
from mikage.core.image_join_rules import DEFAULT_RULE_FIELDS as DEFAULT_JOIN_RULE_FIELDS
from mikage.core.image_joins import DEFAULT_JOIN_FIELDS
from mikage.core.users import DEFAULT_USER_FIELDS
from mikage.core.dashboard_comments import DEFAULT_COMMENT_FIELDS
from mikage.core.dashboard_editing import DEFAULT_EDITING_FIELDS
from mikage.core.notice_table import DEFAULT_NOTICE_FIELDS
from mikage.core.knowledge import tables as knowledge_tables
from mikage.core.tickets import tables as ticket_tables
from mikage.core.dashboard_metrics import DEFAULT_METRIC_FIELDS
from mikage.core.dashboard_revisions import DEFAULT_REVISION_FIELDS
from mikage.core.dashboards import DEFAULT_DASHBOARD_FIELDS
from mikage.core.image_done import DEFAULT_DONE_FIELDS
from mikage.core.image_reviews import DEFAULT_REVIEW_FIELDS
from mikage.core.obs import alerts
from mikage.core.obs.areas import DEFAULT_AREA_FIELDS
from mikage.core.obs.assignments import DEFAULT_ASSIGNMENT_FIELDS
from mikage.core.obs.handover import DEFAULT_HANDOVER_FIELDS
from mikage.core.obs.model import DEFAULT_OBSERVATION_FIELDS
from mikage.core.obs.parts import DEFAULT_PART_FIELDS
from mikage.core.obs.reviews import DEFAULT_REVIEW_FIELDS as DEFAULT_OBS_REVIEW_FIELDS
from mikage.core.obs.taxonomy import DEFAULT_MEMBER_FIELDS, DEFAULT_TAXONOMY_FIELDS
from mikage.core.plan import sight_data, stations
from mikage.core.plan.modes import DEFAULT_MODE_LINK_FIELDS
from mikage.core.plan.outages import DEFAULT_OUTAGE_FIELDS
from mikage.core.request.groups import DEFAULT_GROUP_FIELDS
from mikage.core.request.store import (
    DEFAULT_APPROVAL_FIELDS, DEFAULT_AREA_CHANGE_FIELDS, DEFAULT_HISTORY_FIELDS, DEFAULT_QUOTA_FIELDS, DEFAULT_QUOTA_LOG_FIELDS,
    DEFAULT_QUOTA_SHARE_FIELDS, DEFAULT_REQUEST_FIELDS, DEFAULT_SHOT_FIELDS,
)

README = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "admin", "esri-tables.md")

#: Each table's section and the code's default names by role.
DEFAULTS = {
    "TBL_IMAGING_REQUEST": DEFAULT_REQUEST_FIELDS,
    "TBL_REQUEST_HISTORY": DEFAULT_HISTORY_FIELDS,
    "TBL_REQUEST_GROUP": DEFAULT_GROUP_FIELDS,
    "TBL_REQUEST_SHOT": DEFAULT_SHOT_FIELDS,
    "TBL_IMAGING_QUOTA": DEFAULT_QUOTA_FIELDS,
    "TBL_QUOTA_SHARE": DEFAULT_QUOTA_SHARE_FIELDS,
    "TBL_QUOTA_SHARE_LOG": DEFAULT_QUOTA_LOG_FIELDS,
    "TBL_REQUEST_AREA_CHANGE": DEFAULT_AREA_CHANGE_FIELDS,
    "TBL_REQUEST_APPROVAL": DEFAULT_APPROVAL_FIELDS,
    "TBL_OBSERVATION": DEFAULT_OBSERVATION_FIELDS,
    "TBL_OBSERVATION_AREA": DEFAULT_AREA_FIELDS,
    "TBL_TAXONOMY": DEFAULT_TAXONOMY_FIELDS,
    "TBL_TAXONOMY_MEMBER": DEFAULT_MEMBER_FIELDS,
    "TBL_OBS_PART": DEFAULT_PART_FIELDS,
    "TBL_OBS_REVIEW": DEFAULT_OBS_REVIEW_FIELDS,
    "TBL_ALERT_RULE": alerts.DEFAULT_RULE_FIELDS,
    "TBL_ALERT_GEOFENCE": alerts.DEFAULT_FENCE_FIELDS,
    "TBL_NAMED_AREA": alerts.DEFAULT_PLACE_FIELDS,
    "TBL_ALERT_LOG": alerts.DEFAULT_LOG_FIELDS,
    "TBL_COUNTRY": alerts.DEFAULT_COUNTRY_FIELDS,
    "TBL_ASSIGNMENT": DEFAULT_ASSIGNMENT_FIELDS,
    "TBL_HANDOVER_MEMO": DEFAULT_HANDOVER_FIELDS,
    "TBL_EVENT": events.DEFAULT_EVENT_FIELDS,
    "TBL_EVENT_LINK": events.DEFAULT_LINK_FIELDS,
    "TBL_INTEREST_POINT": interests.DEFAULT_INTEREST_FIELDS,
    "TBL_INTEREST_AREA": interests.DEFAULT_INTEREST_FIELDS,
    "TBL_SATELLITE_OUTAGE": DEFAULT_OUTAGE_FIELDS,
    "TBL_SATELLITE_MODE_LINK": DEFAULT_MODE_LINK_FIELDS,
    "TBL_GROUND_STATION": stations.DEFAULT_STATION_FIELDS,
    "TBL_GROUND_STATION_LINK": stations.DEFAULT_STATION_LINK_FIELDS,
    "TBL_PROCESS_STEP": stations.DEFAULT_STEP_FIELDS,
    "TBL_IMAGE_CORRECTION": DEFAULT_FIX_FIELDS,
    "TBL_IMAGE_JOIN": DEFAULT_JOIN_FIELDS,
    "TBL_IMAGE_JOIN_RULE": DEFAULT_JOIN_RULE_FIELDS,
    "TBL_USERS": DEFAULT_USER_FIELDS,
    "TBL_DASHBOARD": DEFAULT_DASHBOARD_FIELDS,
    "TBL_DASHBOARD_COMMENT": DEFAULT_COMMENT_FIELDS,
    "TBL_DASHBOARD_REVISION": DEFAULT_REVISION_FIELDS,
    "TBL_DASHBOARD_EDITING": DEFAULT_EDITING_FIELDS,
    "TBL_DASHBOARD_METRIC": DEFAULT_METRIC_FIELDS,
    "TBL_IMAGE_DONE": DEFAULT_DONE_FIELDS,
    **{table: ticket_tables.TABLES[key] for key, table in {
        "url": "TBL_TICKET", "projects": "TBL_TICKET_PROJECT", "options": "TBL_TICKET_OPTION", "comments": "TBL_TICKET_COMMENT",
        "changes": "TBL_TICKET_CHANGE", "links": "TBL_TICKET_LINK", "watches": "TBL_TICKET_WATCH", "works": "TBL_TICKET_WORK",
        "plans": "TBL_TICKET_PLAN", "settings": "TBL_TICKET_SETTING"}.items()},
    "TBL_NOTICE": DEFAULT_NOTICE_FIELDS,
    **{table: knowledge_tables.TABLES[key] for key, table in {
        "url": "TBL_KNOWLEDGE", "links": "TBL_KNOWLEDGE_LINK", "figures": "TBL_KNOWLEDGE_FIGURE", "revisions": "TBL_KNOWLEDGE_REVISION"}.items()},
    "TBL_IMAGE_REVIEW": DEFAULT_REVIEW_FIELDS,
    "TBL_REFERENCE_INFO": reference_info.DEFAULT_INFO_FIELDS,
    "TBL_REFERENCE_LINK": reference_info.DEFAULT_LINK_FIELDS,
    "TBL_FEATURE_USE": feature_use.DEFAULT_FIELDS,
    "TBL_BUILDING_OPENING": sight_data.DEFAULT_OPENING_FIELDS,
    "TBL_SIGHT_TARGET": sight_data.DEFAULT_TARGET_FIELDS,
    "TBL_BUILDING": buildings.DEFAULT_BUILDING_FIELDS,
    "TBL_BUILDING_CHANGE": buildings.DEFAULT_CHANGE_FIELDS,
    "TBL_BUILDING_3D": sight_data.DEFAULT_BUILDING3D_FIELDS,
    "TBL_BUILDING_AREA_LINK": sight_data.DEFAULT_AREA_LINK_FIELDS,
    "TBL_ORGANIZATION": organizations.DEFAULT_ORG_FIELDS,
    "TBL_ORG_LINK": organizations.DEFAULT_LINK_FIELDS,
    "TBL_NAMED_AREA_LIST": area_lists.DEFAULT_LIST_FIELDS,
    "TBL_NAMED_AREA_LIST_ITEM": area_lists.DEFAULT_ITEM_FIELDS,
}
NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,29}$")


def _section() -> str:
    with open(README, encoding="utf-8") as f:
        text = f.read()
    start = text.index("\n## Esri 側のテーブル定義\n")
    end = text.find("\n## ", start + 1)
    return text[start:end if end >= 0 else len(text)]


def _tables(section: str) -> dict[str, list[list[str]]]:
    """Each `### \\`TBL_…\\`` section's table rows (cells without backticks)."""
    out: dict[str, list[list[str]]] = {}
    for part in re.split(r"\n### ", section)[1:]:
        m = re.match(r"`(TBL_[A-Z0-9_]+)`", part)
        if not m:
            continue
        rows = [[c.strip().strip("`") for c in line.strip().strip("|").split("|")] for line in part.splitlines() if line.startswith("| `")]
        out[m.group(1)] = rows
    return out


def _slug(heading: str) -> str:
    """GitHub's anchor of a heading."""
    text = heading.strip().lower().replace("`", "")
    return "".join(c for c in text if c in "-_ " or unicodedata.category(c)[0] in "LMN").replace(" ", "-")


def test_every_default_attribute_is_listed_with_its_role():
    tables = _tables(_section())
    for table, defaults in DEFAULTS.items():
        rows = {r[-1]: r[0] for r in tables[table]}
        for role, name in defaults.items():
            assert rows.get(role) == name, f"{table} の {role}"


def test_names_follow_the_rule():
    section = _section()
    tables = _tables(section)
    assert len(tables) >= 20
    for table, rows in tables.items():
        assert NAME.match(table), table
        for row in rows:
            assert NAME.match(row[0]), f"{table}.{row[0]}"
            assert re.match(r"^(String\(\d+\)|Date|Double|Integer|SmallInteger)$", row[2]), f"{table}.{row[0]} の型 {row[2]}"
    for name in edit_stamp.DEFAULT_FIELDS.values():
        assert f"| `{name}` |" in section


def test_links_point_at_headings():
    section = _section()
    with open(README, encoding="utf-8") as f:
        anchors = {_slug(m.group(1)) for m in re.finditer(r"^#+ (.+)$", f.read(), re.MULTILINE)}
    for link in re.findall(r"\]\(#([^)]+)\)", section):
        assert link in anchors, link


def test_the_settings_example_reads_without_problems():
    from mikage.core.config import parse_config_text
    example = _section().split("```jsonc\n", 1)[1].split("```", 1)[0]
    config, problems = parse_config_text(example)
    assert problems == []
    assert config.request_stores[0].history_fields["file"] == "OUTPUT_FILE"
    assert config.image_catalogs[0].fields["source"] == ["COG_URL", "FILE_PATH"]
