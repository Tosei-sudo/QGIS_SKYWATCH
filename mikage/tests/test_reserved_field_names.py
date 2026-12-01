"""
The default names avoid the DBMS's reserved words and the names ArcSDE uses
in a shape (FILE → OUTPUT_FILE, 2026-11-08; the alert rules' AREA →
GEOFENCE_NAME, 2026-11-10); a name set in the settings is used as it is.
"""
from __future__ import annotations

from mikage.core.obs.alerts import DEFAULT_RULE_FIELDS, alert_settings_of, rules_of_rows
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS

RULES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/0"


def test_defaults_avoid_reserved_words():
    assert DEFAULT_HISTORY_FIELDS["file"] == "OUTPUT_FILE"
    assert DEFAULT_RULE_FIELDS["area"] == "GEOFENCE_NAME"


def _rules_source(fields=None):
    problems = []
    settings = alert_settings_of({"rules": {"url": RULES, **({"fields": fields} if fields else {})}, "formats": [{"name": "速報"}]}, problems)
    assert problems == []
    return settings.rules


def test_a_name_set_in_the_settings_is_used_as_it_is():
    rows = [{"KIND": "船舶", "GEOFENCE_NAME": "横須賀", "FENCE": "舞鶴"}]
    assert [r.area for r in rules_of_rows(rows, _rules_source().fields)] == ["横須賀"]
    assert [r.area for r in rules_of_rows(rows, _rules_source({"area": "FENCE"}).fields)] == ["舞鶴"]
