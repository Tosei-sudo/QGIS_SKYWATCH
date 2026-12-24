"""
練習用の設定ファイルを本番の設定ファイルから組み立てる (`training.services`,
core/training/assemble.py) and the edits let through while practising on it.
"""
import os

from mikage.core.config import parse_config
from mikage.core.training.assemble import assembled, edit_allowed, replaced, service_root, services_of, unused_services
from mikage.core.training.settings import training_settings_of

PROD = "https://gis.example.jp/arcgis/rest/services"
MIKAGE = f"{PROD}/MIKAGE/FeatureServer"
PRACTICE = f"{PROD}/MIKAGE_TRAINING/FeatureServer"
OUT = os.path.join("/practice", "出力")


def production() -> dict:
    return {
        "signIn": [{"method": "iwa", "portal": "https://gis.example.jp/portal"}],
        "imageCatalogs": [{"label": "本番カタログ", "url": f"{PROD}/Catalog/FeatureServer/0", "fields": {"source": "PATH"}},
                          {"label": "練習カタログ", "url": f"{PROD}/Catalog/FeatureServer/1", "fields": {"source": "PATH"},
                           "mode": "training"}],
        "satelliteCatalogs": [{"label": "衛星", "url": f"{PROD}/Masters/FeatureServer/0",
                               "fields": {"name": "SAT_NAME", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2"}}],
        "observationStores": [{"label": "観測記録", "url": f"{MIKAGE}/0", "taxonomyTable": f"{PROD}/Masters/FeatureServer/1",
                               "unseen": {"url": f"{MIKAGE}/12?token=x"}}],
        "requestStores": [{"label": "撮像依頼", "url": f"{MIKAGE}/1"}],
        "requestExports": [{"system": "SYS-A", "format": "csv", "columns": [{"key": "ID", "source": "id"}],
                            "folder": "\\\\share\\systems\\a"},
                           {"system": "SYS-J", "format": "json", "schema": "./schemas/j.json"}],
        "alertReports": {"rules": f"{MIKAGE}/3", "formats": [{"name": "標準", "template": "{kind}"}],
                         "file": {"path": "\\\\share\\alerts\\alert_{now:%Y%m%d}.txt", "encoding": "cp932"}},
        "handover": {"table": f"{MIKAGE}/4", "file": "\\\\share\\handover\\memo.txt"},
        "geocoders": [{"type": "features", "label": "地名", "url": f"{PROD}/Masters/FeatureServer/2", "field": "NAME"}],
        "roleGroups": {"groups": {"PLANNER": "0a1b"}},
        "users": f"{MIKAGE}/21",
        "auditLog": {"table": f"{MIKAGE}/22"},
        "featureUse": {"url": f"{MIKAGE}/23"},
        "training": {"services": {MIKAGE: PRACTICE}, "exercises": {"exercises": f"{MIKAGE}/29", "answers": f"{MIKAGE}/30",
                                                                   "results": f"{MIKAGE}/31"}},
    }


def test_services_are_production_and_practice_urls_the_longest_first():
    problems: list[str] = []
    pairs = services_of({f"{MIKAGE}/": PRACTICE, f"{MIKAGE}/3": f"{PRACTICE}/7", "gis": PRACTICE,
                         f"{PROD}/A/FeatureServer": f"{PROD}/A/FeatureServer"}, problems)
    assert pairs == ((f"{MIKAGE}/3", f"{PRACTICE}/7"), (MIKAGE, PRACTICE))
    assert len(problems) == 2 and "「gis」" in problems[0] and "本番と同じ" in problems[1]
    assert services_of("x", problems) == () and "training.services は" in problems[-1]


def test_a_url_under_a_service_is_the_practices_a_whole_step_of_the_path_at_a_time():
    pairs = services_of({MIKAGE: PRACTICE, f"{MIKAGE}/1": f"{PRACTICE}/8"}, [])
    assert replaced(f"{MIKAGE}/0", pairs) == f"{PRACTICE}/0"
    assert replaced(f"{MIKAGE}/1", pairs) == f"{PRACTICE}/8"
    assert replaced(f"{MIKAGE}/12", pairs) == f"{PRACTICE}/12"  # (not …/1's)
    assert replaced(f"{MIKAGE}/1/query?where=1%3D1", pairs) == f"{PRACTICE}/8/query?where=1%3D1"
    assert replaced(MIKAGE.upper().replace("HTTPS", "https"), pairs) == PRACTICE
    assert replaced(f"{PROD}/MIKAGE2/FeatureServer/0", pairs) is None
    assert service_root(f"{PROD}/Folder/Name/MapServer/3/query") == f"{PROD}/Folder/Name/MapServer"
    assert service_root("https://example.jp/a/b") is None


def test_the_practice_settings_are_the_productions_on_the_practice_services():
    made = assembled(production(), services_of({MIKAGE: PRACTICE}, []), "/etc/mikage/config.json", OUT)
    value = made.value
    store = value["observationStores"][0]
    assert store["url"] == f"{PRACTICE}/0" and store["unseen"]["url"] == f"{PRACTICE}/12?token=x"
    # Not under the services named: the production's, read only.
    assert store["taxonomyTable"] == f"{PROD}/Masters/FeatureServer/1"
    assert value["satelliteCatalogs"][0]["url"] == f"{PROD}/Masters/FeatureServer/0"
    assert value["requestStores"][0]["url"] == f"{PRACTICE}/1"
    assert value["alertReports"]["rules"] == f"{PRACTICE}/3" and value["handover"]["table"] == f"{PRACTICE}/4"
    assert value["signIn"] == production()["signIn"]
    # The production's only: left out (the image catalogs shown by their mode, as with any practice).
    assert not {"roleGroups", "users", "auditLog", "featureUse", "training", "imageCatalogs"} & set(value)
    assert made.left_out == ["roleGroups", "users", "auditLog", "featureUse", "training", "imageCatalogs"]
    # The files MIKAGE writes: into the practice's folder (their names kept); a relative path made whole.
    systems = value["requestExports"]
    assert systems[0]["folder"] == os.path.join(OUT, "撮像計画ファイル") and "folder" not in systems[1]
    assert systems[1]["schema"].replace("\\", "/") == "/etc/mikage/schemas/j.json"
    assert value["alertReports"]["file"] == {"path": os.path.join(OUT, "通報", "alert_{now:%Y%m%d}.txt"), "encoding": "cp932"}
    assert value["handover"]["file"] == os.path.join(OUT, "引き継ぎ", "memo.txt")
    # What was done.
    assert made.replaced == 5
    assert made.kept == [f"{PROD}/Masters/FeatureServer"] and made.unused == []
    head = made.head("/etc/mikage/config.json")
    assert "置き換えた URL: 5 件" in head and f"  {PROD}/Masters/FeatureServer" in head and "担当・利用者" in head
    # The production's value is not changed.
    assert production()["observationStores"][0]["url"] == f"{MIKAGE}/0"
    # The practice's settings read as any settings file.
    _config, problems = parse_config(value)
    assert problems == []


def test_a_service_named_that_no_url_is_under_is_a_problem_of_the_settings_file():
    value = production()
    value["training"]["services"][f"{PROD}/Typo/FeatureServer"] = PRACTICE + "2"
    config, problems = parse_config(value)
    assert [p for p in problems if "training" in p] == [
        f"training.services の「{PROD}/Typo/FeatureServer」は、この設定ファイルのどの URL にもない（練習用に置き換えるものなし）"]
    assert config.training.assembled and not config.training.builtin
    # Only the left-out keys' URLs under it: nothing to make the practice's either.
    assert unused_services({"users": f"{MIKAGE}/20"}, ((MIKAGE, PRACTICE),)) != []


def test_config_or_services_not_both():
    problems: list[str] = []
    settings = training_settings_of({"config": "./training.jsonc", "services": {MIKAGE: PRACTICE}}, problems)
    assert settings.config and settings.services == () and not settings.assembled
    assert problems == ["training.config と training.services はどちらか一方で指定（config を使用）"]
    settings = training_settings_of({"services": {MIKAGE: PRACTICE}}, [])
    assert settings.assembled and not settings.builtin and settings.services == ((MIKAGE, PRACTICE),)


def test_edits_while_practising_go_only_to_the_practice_services_and_the_results_table():
    to = (PRACTICE, f"{MIKAGE}/31")
    assert edit_allowed(f"{PRACTICE}/0/applyEdits", to)
    assert edit_allowed(f"{PRACTICE}/applyEdits", to)
    assert edit_allowed(f"{MIKAGE}/31/addFeatures", to)
    assert not edit_allowed(f"{MIKAGE}/3/applyEdits", to)
    assert not edit_allowed(f"{MIKAGE}/310/applyEdits", to)
    assert not edit_allowed(f"{PROD}/Masters/FeatureServer/1/applyEdits", to)
