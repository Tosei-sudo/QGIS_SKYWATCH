"""チケット管理's settings and tables (core/tickets/tables.py), and the sample server's (core/training: its rows' files too)."""
import json
import os
import sys

import pytest

from mikage.core.config import parse_config
from mikage.core.tickets.tables import SAID, NEEDED, TABLES, tickets_settings_of
from mikage.core.tickets.templates import BY_ID, CLASSES, COLORS, STATE, TEMPLATES
from mikage.core.training import sample, server

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis"))
import mikage_schema as schema  # noqa: E402

ROOT = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/"
WHOLE = {key: f"{ROOT}{i}" for i, key in enumerate(TABLES, 68)}


def test_the_ten_tables_or_none():
    config, problems = parse_config({"tickets": {**WHOLE, "feedbackProject": "TP-ABCDEFGH"}})
    assert not problems and set(config.tickets.tables) == set(TABLES) and config.tickets.feedback_project == "TP-ABCDEFGH"
    assert config.tickets.tables["url"].fields["no"] == "TICKET_NO"

    problems = []
    assert tickets_settings_of({k: v for k, v in WHOLE.items() if k != "plans"}, problems) is None
    assert problems == ["tickets に表の指定なし: plans（チケット管理は 10 個の表がそろうと使用可能）"]
    problems = []
    assert tickets_settings_of("https://…", problems) is None and len(problems) == 1


def test_the_attributes_can_be_renamed_and_a_wrong_key_is_told():
    problems = []
    found = tickets_settings_of({**WHOLE, "fields": {"title": "SUBJECT"}, "where": "PROJECT_ID <> 'x'",
                                 "options": {"url": ROOT + "69", "fields": {"name": "LABEL"}}, "feedback": "x"}, problems)
    assert found.tables["url"].fields["title"] == "SUBJECT" and found.tables["url"].where == "PROJECT_ID <> 'x'"
    assert found.tables["options"].fields["name"] == "LABEL"
    assert len(problems) == 1 and problems[0].startswith("tickets.feedback は使用不可のキー")


def test_every_table_says_what_it_is_and_needs():
    assert set(NEEDED) == set(TABLES) == set(SAID) == {key for key, _table in schema.TICKET_KEYS}
    for key, roles in NEEDED.items():
        assert set(roles) <= set(TABLES[key]), key


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_a_template_has_a_state_of_each_class(template):
    states = [c for c in template.choices if c.type == STATE]
    assert {c.state_class for c in states} == set(CLASSES) and all(c.color in COLORS for c in template.choices)
    assert [CLASSES.index(c.state_class) for c in states] == sorted(CLASSES.index(c.state_class) for c in states)
    assert BY_ID[template.id] is template


def test_the_sample_server_has_the_tables_as_the_schema_makes_them():
    layers = {name: layer for layer, (_key, name) in zip(sample.ticket_layers("yamada", True), sample.TICKET_LAYERS)}
    kinds = {"TEXT": "string", "DATE": "date", "DOUBLE": "double", "LONG": "integer", "SHORT": "smallinteger"}
    for (key, name), (_k, table) in zip(sample.TICKET_LAYERS, schema.TICKET_KEYS):
        spec = schema.BY_NAME[table]
        given = layers[name]["fields"]
        assert list(given) == [f.name for f in spec.fields], table
        for f in spec.fields:
            kind = given[f.name]
            kind, length = (kind["type"], kind["length"]) if isinstance(kind, dict) else (kind, None)
            assert kind == kinds[f.type], f"{table}.{f.name}"
            if f.type == "TEXT" and f.name != "BODY":
                assert length == (f.length if f.length not in (64, 255) else None), f"{table}.{f.name}"
        assert bool(layers[name].get("hasAttachments")) == spec.attachments, table


@pytest.fixture
def rest(tmp_path):
    store = server.Store(str(tmp_path / "mock.sqlite"))
    server.load_services(store, {"services": [{"name": "Tickets", "layers": sample.ticket_layers("yamada", True)}]})
    service = server.Service(store, log=lambda *_a: None)
    yield lambda path, form=None, files=None: service.answer("/arcgis/rest/services/Tickets/FeatureServer/" + path, form or {}, {}, files)
    store.close()


def test_the_sample_server_numbers_a_ticket_and_keeps_its_files(rest):
    assert rest("0")["hasAttachments"] is True and rest("1")["hasAttachments"] is False
    added = rest("0/applyEdits", {"adds": json.dumps([{"attributes": {"TICKET_ID": "TK-1", "TITLE": "a"}}, {"attributes": {"TICKET_ID": "TK-2"}}])})
    first, second = [r["objectId"] for r in added["addResults"]]
    numbers = [f["attributes"]["TICKET_NO"] for f in rest("0/query", {"where": "1=1", "outFields": "TICKET_NO"})["features"]]
    assert numbers == ["TKT-000001", "TKT-000002"]

    file = rest(f"0/{first}/addAttachment", files={"attachment": ("画面.png", b"\x89PNG")})["addAttachmentResult"]["objectId"]
    assert rest(f"0/{first}/attachments")["attachmentInfos"] == [{"id": file, "contentType": "image/png", "size": 4, "name": "画面.png"}]
    assert rest(f"0/{second}/attachments")["attachmentInfos"] == []
    assert rest(f"0/{first}/attachments/{file}") == server.Raw(b"\x89PNG", "image/png")
    assert rest(f"0/{first}/deleteAttachments", {"attachmentIds": str(file)})["deleteAttachmentResults"][0]["success"] is True
    assert rest(f"0/{first}/attachments")["attachmentInfos"] == []
    with pytest.raises(server.ServiceError):
        rest("1/1/attachments")
