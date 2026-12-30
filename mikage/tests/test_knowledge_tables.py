"""`knowledge` of the settings file (core/knowledge/tables.py): the four tables together, or not at all and why."""
from __future__ import annotations

from mikage.core.config import parse_config
from tools.arcgis import mikage_schema as schema

URL = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer"
TABLES = {"url": f"{URL}/79", "links": f"{URL}/80", "figures": f"{URL}/81", "revisions": f"{URL}/82"}


def test_the_four_tables_are_read_with_their_own_names():
    config, problems = parse_config({"knowledge": {**TABLES, "fields": {"title": "SUBJECT"}, "links": {"url": f"{URL}/80", "where": "1=1"}}})
    assert not problems
    tables = config.knowledge.tables
    assert tables["url"].fields["title"] == "SUBJECT" and tables["url"].fields["body"] == "BODY" and tables["links"].where == "1=1"


def test_one_missing_and_the_feature_is_not_offered():
    config, problems = parse_config({"knowledge": {k: v for k, v in TABLES.items() if k != "figures"}})
    assert config.knowledge is None and any("figures" in p for p in problems)
    config, problems = parse_config({"knowledge": f"{URL}/79"})
    assert config.knowledge is None and any("knowledge は" in p for p in problems)
    assert any("knowledge.comments" in p for p in parse_config({"knowledge": {**TABLES, "comments": URL}})[1])


def test_the_tools_write_the_setting_with_all_four():
    assert [t for _key, t in schema.KNOWLEDGE_KEYS] == ["TBL_KNOWLEDGE", "TBL_KNOWLEDGE_LINK", "TBL_KNOWLEDGE_FIGURE", "TBL_KNOWLEDGE_REVISION"]
    assert schema.BY_NAME["TBL_KNOWLEDGE_FIGURE"].attachments
