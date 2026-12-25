"""
tools/config_builder.html (the settings file maker) carries a copy of the
plugin's keys, field roles and choices. This checks the copy is current.

To update it after changing the plugin:

    python3 -m mikage.tests.test_config_builder
"""
import glob
import json
import os
import re
import shutil
import subprocess

import pytest

HTML = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "config_builder.html")
BLOCK = re.compile(r'(<script type="application/json" id="plugin-constants">\n)(.*?)(\n</script>)', re.S)


def plugin_constants() -> dict:
    """What the tool needs from the plugin, from the plugin's own definitions."""
    from mikage.core import (
        ai_results, audit, basemaps, buildings, config, coords, dashboard_comments, dashboard_editing, dashboard_metrics, dashboard_revisions, dashboards, edit_stamp, events, feature_use, geo_fix, geocode, image_done, image_join_rules, image_joins, image_reviews, interests, layer_templates, moving,
        named_areas, organizations, overviews, preload, reference_info, roles, sign_in, startup_layers, users,
    )
    from mikage.core.ai import model_config, transfer
    from mikage.core.catalog import config as catalog_config
    from mikage.core.enhance import ops as enhance_ops, pipeline
    from mikage.core.obs import export as obs_export
    from mikage.core.obs import alerts, assignments, continuation, glossary, handover, model as obs_model, self_check
    from mikage.core.obs import areas as obs_areas
    from mikage.core.obs import near_places, parts as obs_parts
    from mikage.core.obs import reviews as obs_reviews
    from mikage.core.obs import taxonomy as obs_taxonomy
    from mikage.core.plan import modes, names, outages, satellites, sight_data, stations
    from mikage.core.request import export, groups as request_groups, link_id, result_file, store as request_store, systems
    from mikage.core.training import assemble as training_assemble, exercises as training_exercises, settings as training_settings

    return {
        "keys": list(config.KEYS),
        "roles": {
            "imageCatalogs": list(catalog_config.FIELD_ROLES),
            "satelliteCatalogs": list(satellites.SATELLITE_ROLES),
            "sensorCatalogs": list(modes.SENSOR_ROLES),
            "satelliteAliases": list(names.ALIAS_ROLES),
            "requestStores": dict(request_store.DEFAULT_REQUEST_FIELDS),
            "requestHistory": dict(request_store.DEFAULT_HISTORY_FIELDS),
            "requestGroups": dict(request_groups.DEFAULT_GROUP_FIELDS),
            "requestShots": dict(request_store.DEFAULT_SHOT_FIELDS),
            "requestQuotas": dict(request_store.DEFAULT_QUOTA_FIELDS),
            "requestAreaChanges": dict(request_store.DEFAULT_AREA_CHANGE_FIELDS),
            "requestApprovals": dict(request_store.DEFAULT_APPROVAL_FIELDS),
            "requestQuotaShares": dict(request_store.DEFAULT_QUOTA_SHARE_FIELDS),
            "requestQuotaLog": dict(request_store.DEFAULT_QUOTA_LOG_FIELDS),
            "observationStores": dict(obs_model.DEFAULT_OBSERVATION_FIELDS),
            "observationAreas": dict(obs_areas.DEFAULT_AREA_FIELDS),
            "taxonomyTable": dict(obs_taxonomy.DEFAULT_TAXONOMY_FIELDS),
            "taxonomyMembers": dict(obs_taxonomy.DEFAULT_MEMBER_FIELDS),
            "observationParts": dict(obs_parts.DEFAULT_PART_FIELDS),
            "observationReviews": dict(obs_reviews.DEFAULT_REVIEW_FIELDS),
            "movingFeeds": list(moving.ROLES),
            "detectionOutputs": list(transfer.TRANSFER_ROLES),
            "aiResultSources": list(ai_results.RESULT_ROLES),
            "editTracking": dict(edit_stamp.DEFAULT_FIELDS),
            "alertRules": dict(alerts.DEFAULT_RULE_FIELDS),
            "alertGeofences": dict(alerts.DEFAULT_FENCE_FIELDS),
            "alertPlaces": dict(alerts.DEFAULT_PLACE_FIELDS),
            "alertCountries": dict(alerts.DEFAULT_COUNTRY_FIELDS),
            "alertLog": dict(alerts.DEFAULT_LOG_FIELDS),
            "assignments": dict(assignments.DEFAULT_ASSIGNMENT_FIELDS),
            "imageReviews": dict(image_reviews.DEFAULT_REVIEW_FIELDS),
            "handoverMemos": dict(handover.DEFAULT_HANDOVER_FIELDS),
            "eventLayer": dict(events.DEFAULT_EVENT_FIELDS),
            "eventLinks": dict(events.DEFAULT_LINK_FIELDS),
            "referenceInfo": dict(reference_info.DEFAULT_INFO_FIELDS),
            "referenceLinks": dict(reference_info.DEFAULT_LINK_FIELDS),
            "interests": dict(interests.DEFAULT_INTEREST_FIELDS),
            "areaCategories": dict(named_areas.DEFAULT_CATEGORY_FIELDS),
            "users": dict(users.DEFAULT_USER_FIELDS),
            "dashboards": dict(dashboards.DEFAULT_DASHBOARD_FIELDS),
            "dashboardComments": dict(dashboard_comments.DEFAULT_COMMENT_FIELDS),
            "dashboardRevisions": dict(dashboard_revisions.DEFAULT_REVISION_FIELDS),
            "dashboardEditing": dict(dashboard_editing.DEFAULT_EDITING_FIELDS),
            "dashboardMetrics": dict(dashboard_metrics.DEFAULT_METRIC_FIELDS),
            "imageDone": dict(image_done.DEFAULT_DONE_FIELDS),
            "satelliteModes": dict(modes.DEFAULT_MODE_LINK_FIELDS),
            "satelliteOutages": dict(outages.DEFAULT_OUTAGE_FIELDS),
            "glossary": dict(glossary.DEFAULT_GLOSSARY_FIELDS),
            "imageCorrections": dict(geo_fix.DEFAULT_FIX_FIELDS),
            "imageJoins": dict(image_joins.DEFAULT_JOIN_FIELDS),
            "imageJoinRules": dict(image_join_rules.DEFAULT_RULE_FIELDS),
            "featureUse": dict(feature_use.DEFAULT_FIELDS),
            "buildings": dict(buildings.DEFAULT_BUILDING_FIELDS),
            "buildingChanges": dict(buildings.DEFAULT_CHANGE_FIELDS),
            "groundStations": dict(stations.DEFAULT_STATION_FIELDS),
            "groundStationLinks": dict(stations.DEFAULT_STATION_LINK_FIELDS),
            "processSteps": dict(stations.DEFAULT_STEP_FIELDS),
            "organizations": dict(organizations.DEFAULT_ORG_FIELDS),
            "orgLinks": dict(organizations.DEFAULT_LINK_FIELDS),
            "sightOpenings": dict(sight_data.DEFAULT_OPENING_FIELDS),
            "sightTargets": dict(sight_data.DEFAULT_TARGET_FIELDS),
            "sightBuildings3d": dict(sight_data.DEFAULT_BUILDING3D_FIELDS),
            "sightAreaLinks": dict(sight_data.DEFAULT_AREA_LINK_FIELDS),
        },
        "buildingsViewWidth": [buildings.VIEW_WIDTH, buildings.MAX_VIEW_WIDTH],
        "sightRadius": [sight_data.RADIUS, sight_data.MAX_RADIUS],
        "roleCodes": [[r.code, r.name] for r in roles.ROLES],
        "alertSources": list(alerts.SOURCES),
        "alertTimeSources": list(alerts.TIME_SOURCES),
        "alertAngleSources": list(alerts.ANGLE_SOURCES),
        "alertListSources": list(alerts.LIST_SOURCES),
        "alertMailPlaces": list(alerts.MAIL_PLACES),
        "alertMailEncodings": sorted(set(alerts.MAIL_ENCODINGS.values()), reverse=True),
        "alertMailLength": [alerts.DEFAULT_MAIL_LENGTH, alerts.MIN_MAIL_LENGTH],
        "alertObjectSources": list(alerts.OBJECT_SOURCES),
        "alertListObjects": list(alerts.LIST_OBJECTS),
        "alertPlaceSources": list(alerts.PLACE_FIELD_SOURCES),
        "alertPlaceObjects": list(alerts.PLACE_OBJECTS),
        "alertNearMaxKm": near_places.MAX_NEAR_KM,
        "alertObjectLayers": {what: {"key": LAYER_KEYS[name][0], "label": label, "roles": LAYER_KEYS[name][1]}
                              for what, (name, label) in alerts.OBJECT_LAYERS.items()},
        "alertLevelKeys": list(alerts.LEVEL_KEYS),
        "anglePresets": dict(coords.ANGLE_PRESETS),
        "anglePlaces": list(coords.ANGLE_PLACES),
        "obsExportSources": list(obs_export.SOURCES),
        "obsExportFileSources": list(obs_export.FILE_SOURCES),
        "obsGeometries": list(obs_export.GEOMETRIES),
        "obsPlaceSources": list(obs_export.PLACE_SOURCES),
        "obsBuiltinFormats": [obs_export.BUILTIN_CSV, obs_export.BUILTIN_JSON],
        "exportSources": list(export.SOURCES),
        "exportListSources": list(export.LIST_SOURCES),
        "geometries": list(export.GEOMETRIES),
        "exportFormats": list(systems.FORMATS),
        "resultTargets": list(result_file.TARGETS),
        "resultKeySources": list(result_file.KEY_SOURCES),
        "resultMatchKeys": list(result_file.MATCH_KEYS),
        "linkIdChars": dict(link_id.ALPHABETS),
        "linkIdLength": [link_id.MIN_LENGTH, link_id.MAX_LENGTH, link_id.DEFAULT_LENGTH],
        "resultGeometries": list(result_file.GEOMETRIES),
        "resultEncodings": sorted(set(result_file.ENCODINGS.values())),
        "resultWords": {result_file.ADOPTED: list(result_file.DEFAULT_ADOPTED), result_file.REJECTED: list(result_file.DEFAULT_REJECTED),
                        result_file.WAITING: list(result_file.DEFAULT_WAITING)},
        "encodings": sorted(set(systems.ENCODINGS.values())),
        "areaShapes": dict(systems.AREA_SHAPES),
        "auditKinds": {k: v for k, v in audit.KINDS.items()},
        "auditFormats": list(audit.FORMATS),
        "layerTypes": list(startup_layers.TYPES),
        "baseMapTypes": list(basemaps.TYPES),
        "defaultBaseMaps": [b.id for b in basemaps.DEFAULT_BASE_MAPS],
        "geocoderTypes": list(geocode.GEOCODER_TYPES),
        "feedTypes": list(moving.FEED_TYPES),
        "feedKinds": list(moving.KINDS),
        "detectTasks": list(model_config.DETECT_TASKS),
        "continueKinds": [[k, f"{k}（{v}）"] for k, v in continuation.KIND_TEXT.items()],
        "detectFormats": list(model_config.DETECT_FORMATS),
        "detectionStatuses": list(transfer.STATUSES),
        "resamplings": list(overviews.RESAMPLINGS),
        "compressions": list(overviews.COMPRESSIONS),
        "overviewLocations": list(overviews.LOCATIONS),
        "overviewScopes": list(overviews.SCOPES),
        "presets": list(pipeline.PRESETS),
        "geometryTypes": list(layer_templates.GEOMETRY_NAMES),
        "fieldTypes": list(layer_templates.DESIGN_TYPES),
        "signInMethods": [[k, v] for k, v in sign_in.METHODS.items()],
        "preloadItems": [[k, v] for k, v in preload.ITEMS.items()],
        "trainingMasters": [[k, v] for k, v in training_settings.MASTERS.items()],
        "trainingLeftOut": [[k, training_assemble.LEFT_OUT_NAMES[k]] for k in training_assemble.LEFT_OUT],
        "scoringItems": [[k, v] for k, v in training_exercises.ITEM_NAMES.items()],
        "buildingStates": list(buildings.STATES),
        "selfChecks": [[c, self_check.CHECK_LABELS[c]] for c in self_check.CHECKS],
        "assignmentModes": list(assignments.MODES),
        "areaUses": list(named_areas.AREA_USES),
        "specUses": list(obs_taxonomy.SPEC_USES),
        "satelliteDefaults": dict(satellites.BUILT_IN_DEFAULTS),
        "enhanceOps": {op: {"params": {k: dict(v) for k, v in info["params"].items()}, "value": info["value"]} for op, info in enhance_ops.OP_INFO.items()},
    }


#: alerts.OBJECT_LAYERS' AlertSettings attributes: their key in alertReports and their roles' constants.
LAYER_KEYS = {"countries": ("countries", "alertCountries"), "named_areas": ("namedAreas", "alertPlaces"),
              "geofences": ("geofences", "alertGeofences"), "rules": ("rules", "alertRules")}


def _read():
    with open(HTML, encoding="utf-8") as f:
        return f.read()


def test_constants_match_the_plugin():
    m = BLOCK.search(_read())
    assert m, "plugin-constants の script なし"
    assert json.loads(m.group(2)) == plugin_constants(), (
        "tools/config_builder.html の定数が古い: python3 -m mikage.tests.test_config_builder で更新")


#: The builder's reading of a catalog's 対比表 (試し読み), between its two marks.
WORDS = re.compile(r"/\* --- 機密区分の対比表の読み方（.*?\*/\n(.*?)/\* --- 機密区分の対比表の読み方 ここまで", re.S)


@pytest.mark.skipif(shutil.which("node") is None, reason="node only here")
def test_the_trial_reads_a_catalogs_words_as_the_plugin_does():
    from mikage.core.classification import classification_of, words_of

    marks = {"levels": [{"code": "O", "name": "公開"}, {"code": "S", "name": "秘密"}, "極秘"],
             "categories": [{"code": "B", "name": "営業情報"}, {"code": "T", "name": "技術情報"}, "特許"], "default": "秘密"}
    words = {"rules": [{"match": "S-TEC*", "level": "秘密", "categories": ["T"]}, {"match": "s-*biz*", "level": "S", "categories": ["営業情報", "社外秘"]},
                       {"match": "TS*", "level": "極秘"}, {"match": "x.y+(1)", "level": "公開"}, {"field": "REMARKS", "match": "*PATENT*", "categories": ["特許"]}],
             "default": {"level": "公開", "categories": ["特許"]}}
    given = [{"CLS": c, "REMARKS": r, "KIND": k} for c in ("", "S-TEC", "Ｓ－ＴＥＣ-02", "S-TEC-BIZ", "ts", "X.Y+(1)", "xzy+(1)", "O", "極秘", "？") for r in ("", "a Patent b")
             for k in ("", "T,営業情報", "営業情報・技術情報", "未知、P", "謎・B・別の謎・ ・T")]
    settings = classification_of(marks, [])
    problems = []
    read = words_of(words, problems, "x", "CLS", "KIND")
    assert problems == []
    expected = []
    for row in given:
        m = settings.named(read.value_of(row.get, settings))
        expected.append(m and {"level": m.level.name, "categories": [c.name for c in m.categories]})
    script = (f"{WORDS.search(_read()).group(1)}\nconst d = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "console.log(JSON.stringify(d.given.map((r) => wordsValue(d.words, { securityLevel: 'CLS', securityCategory: 'KIND' }, d.marks, (n) => r[n]))));")
    out = subprocess.run(["node", "-e", script], input=json.dumps({"given": given, "words": words, "marks": marks}), capture_output=True, text=True, encoding="utf-8", check=True)
    for row, plugin, page in zip(given, expected, json.loads(out.stdout)):
        assert page == plugin, row


def test_every_key_has_a_page():
    text = _read()
    from mikage.core.config import KEYS

    for key in KEYS:
        assert re.search(r'\{ key: "%s",' % key, text), f"{key} の画面なし"


#: Enough of a page for the tool's script to load in node: every element, and whatever is asked of it, is an `any()`.
PAGE = """
const any = () => { const own = {}; return new Proxy(function () {}, {
  get: (_t, k) => (k === Symbol.toPrimitive ? () => "" : k === Symbol.iterator ? () => [][Symbol.iterator]() : k in own ? own[k] : (own[k] = any())),
  set: (_t, k, v) => ((own[k] = v), true), apply: () => any(), construct: () => any() }); };
const [constants, script, given] = JSON.parse(require("fs").readFileSync(0, "utf8"));
const document = { getElementById: (id) => (id === "plugin-constants" ? { textContent: constants } : any()), createElement: any, addEventListener: any };
const localStorage = { getItem: () => null, setItem: () => {} }, location = { hash: "" }, window = any();
eval(script + `;console.log(JSON.stringify(given.map((c) => { state = c; return check().filter((x) => !x.warn).map((x) => x.text); })));`);
"""


def documented_settings() -> list[tuple[str, dict]]:
    """The settings the documents show (a whole file, or `"key": …` of one), with where."""
    from mikage.core.config import KEYS, load_jsonc

    root = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    out = []
    for path in [os.path.join(root, "README.md"), *sorted(glob.glob(os.path.join(root, "docs", "**", "*.md"), recursive=True))]:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for m in re.finditer(r"```jsonc?\n(.*?)```", text, re.S):
            for block in (m.group(1), "{" + m.group(1) + "\n}"):
                try:
                    value = load_jsonc(block)
                except ValueError:
                    continue
                if isinstance(value, dict) and set(value) & set(KEYS):
                    out.append((f"{os.path.relpath(path, root)}:{text[:m.start()].count(chr(10)) + 1}", value))
                break
    return out


@pytest.mark.skipif(shutil.which("node") is None, reason="node only here")
def test_settings_the_plugin_reads_are_no_problem_here():
    from mikage.core.config import parse_config

    given = [(at, value) for at, value in documented_settings() if not parse_config(value)[1]]
    assert len(given) > 30
    field = {"source": "place", "fallback": {"source": ["imageName", {"source": "imageTime", "format": "%H%M"}]}}
    given += [("placeKinds", {"alertReports": {"formats": [{"name": "速報", "fields": ["kind", {**field, "placeKinds": kinds}], "columns": {"PLACE": field}}]}}) for kinds in ("港", ["港", 3])]
    bad = {"alertReports": {"formats": [{"name": "速報", "fields": [{"source": "place", "fallback": {"source": "nothing"}}, {"source": "place", "fallback": 5}]}]}}
    text = _read()
    script = re.search(r"<script>\n(.*)\(function start\(\) ", text, re.S).group(1)  # without drawing the page
    out = subprocess.run(["node", "-e", PAGE], input=json.dumps([BLOCK.search(text).group(2), script, [v for _at, v in given] + [bad]]),
                         capture_output=True, text=True, encoding="utf-8", check=True)
    *said, wrong = json.loads(out.stdout)
    assert {at: problems for (at, _v), problems in zip(given, said) if problems} == {}
    assert len(wrong) == 2 and "nothing" in wrong[0]


def write():
    text = _read()
    block = json.dumps(plugin_constants(), ensure_ascii=False, indent=1)
    new = BLOCK.sub(lambda m: m.group(1) + block + m.group(3), text) if BLOCK.search(text) else text
    with open(HTML, "w", encoding="utf-8") as f:
        f.write(new)


if __name__ == "__main__":
    write()
    print("updated", os.path.normpath(HTML))
