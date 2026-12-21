"""
外部ソフトで開く (core/external_apps.py, tsudo 2026-12-18): the settings file's `externalApps`, the command (the image's
file as the first argument) and the environment the program gets (QGIS's own taken out).
"""
import os

from mikage.core.config import parse_config
from mikage.core.external_apps import ExternalApp, child_environment, command, external_apps_of, linked_apps, program_name


def test_the_programs_are_read_in_order_with_their_labels():
    problems = []
    apps = external_apps_of([
        {"label": "ENVI", "path": "%ProgramFiles%/Harris/ENVI57/envi.exe"},
        {"path": "C:\\Tools\\viewer.EXE"},
        "D:/bin/gimp.exe",
        {"label": "ENVI", "path": "C:/other.exe"},
        {"label": "なし"},
        3,
    ], problems)
    assert [(a.label, a.path) for a in apps] == [
        ("ENVI", "%ProgramFiles%/Harris/ENVI57/envi.exe"), ("viewer", "C:\\Tools\\viewer.EXE"), ("gimp", "D:/bin/gimp.exe")]
    assert problems == ["externalApps[3] の label「ENVI」が重複", "externalApps[4] に path（ソフトのファイルのパス）なし",
                        "externalApps[5] はオブジェクトで指定"]
    problems = []
    assert external_apps_of({"path": "x"}, problems) == [] and problems == ["externalApps は配列で指定"]
    assert external_apps_of([], []) == [] and external_apps_of(None, []) == []


def test_the_settings_file_carries_them():
    config, problems = parse_config({"externalApps": [{"label": "ENVI", "path": "C:/envi.exe"}]})
    assert problems == [] and config.external_apps == [ExternalApp("ENVI", "C:/envi.exe")]
    config, problems = parse_config({})
    assert problems == [] and config.external_apps == []


def test_the_path_takes_environment_variables():
    app = ExternalApp("ENVI", "%PROGRAMFILES%/Harris/envi.exe")
    assert app.program({"ProgramFiles": "/opt/pf"}) == os.path.normpath("/opt/pf/Harris/envi.exe")
    # Not set: as written.
    assert app.program({}) == os.path.normpath("%PROGRAMFILES%/Harris/envi.exe")
    assert program_name("/Applications/GIMP.app/") == "GIMP" and program_name("tool") == "tool"


def test_the_file_is_the_first_argument():
    assert command("/opt/envi/envi", "/data/a b/x.tif", "linux") == ["/opt/envi/envi", os.path.normpath("/data/a b/x.tif")]
    assert command("/Applications/GIMP.app", "/data/x.tif", "darwin") == ["open", "-a", "/Applications/GIMP.app", "/data/x.tif"]


def test_qgis_own_environment_is_taken_out():
    sep = os.pathsep
    root = "/opt/QGIS 3.34"
    env = {
        "PATH": sep.join([f"{root}/bin", "/usr/bin", f"{root}/apps/qgis-ltr/bin", "", "/opt/envi/bin"]),
        "PYTHONHOME": f"{root}/apps/Python312",
        "PYTHONPATH": f"{root}/apps/qgis-ltr/python",
        "QT_PLUGIN_PATH": sep.join([f"{root}/apps/qgis-ltr/qtplugins", f"{root}/apps/qt5/plugins"]),
        "GDAL_DATA": f"{root}/apps/gdal/share/gdal",
        "OSGEO4W_ROOT": root,
        "IDL_DIR": "/opt/envi/idl",
        "USERNAME": "someone",
        "QGIS_LIKE_BUT_NOT": "/opt/QGIS 3.34-other/x",
    }
    out = child_environment(env, [root])
    assert out == {"PATH": sep.join(["/usr/bin", "/opt/envi/bin"]), "IDL_DIR": "/opt/envi/idl", "USERNAME": "someone",
                   "QGIS_LIKE_BUT_NOT": "/opt/QGIS 3.34-other/x"}
    # A short name of the same folder (Windows' C:\\PROGRA~1\\QGIS33~1): by its long form.
    short = {"PYTHONHOME": "/opt/QGIS33~1/apps/Python312", "HOME": "/home/x"}
    assert child_environment(short, [root], lambda p: p.replace("QGIS33~1", "QGIS 3.34")) == {"HOME": "/home/x"}
    # No roots (QGIS is the system's): all as it is.
    assert child_environment(env, []) == env


def test_the_programs_ticked_get_the_images_opened():
    """「ENVI と連携」: those ticked (by label), as the settings file orders them; a label no longer there is nobody."""
    envi, viewer = ExternalApp("ENVI", "C:/envi.exe"), ExternalApp("画像ビューア", "C:/viewer.exe")
    assert linked_apps([envi, viewer], []) == []
    assert linked_apps([envi, viewer], ["画像ビューア", "前のソフト", "ENVI"]) == [envi, viewer]
    assert linked_apps([], ["ENVI"]) == []
