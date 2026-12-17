"""
外部ソフトで開く (tsudo 2026-12-18, core/external_apps.py) in QGIS: the image catalog's 「その他」 and right-click
menu, the raster layers' right-click menu and the menu's 「外部ソフトで開く…」 hand an image's file to a program of
`externalApps` as its first argument. The program here is a small script that writes down what it was given.
"""
import json
import os
import stat

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsMapLayerType, QgsProject  # noqa: E402

from mikage.features.images import EXTERNAL_ENTRY, Images  # noqa: E402
from mikage.qgis_io import external_apps_io  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import plugin, searched  # noqa: E402,F401 (the fixture)
from mikage.ui import external_apps as external_ui  # noqa: E402


def program(folder, name="viewer.sh"):
    """A program that writes down its first argument (and whether it got QGIS's own variable) in handed.txt beside it."""
    path = folder / name
    path.write_text('#!/bin/sh\nprintf \'%s|%s\\n\' "$1" "${MIKAGE_TEST_QGIS:-none}" >> "$(dirname "$0")/handed.txt"\n',
                    encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def handed(folder, n):
    """The lines the program wrote, once there are `n`."""
    out = folder / "handed.txt"
    assert wait_for(lambda: out.exists() and len(out.read_text(encoding="utf-8").splitlines()) >= n)
    return out.read_text(encoding="utf-8").splitlines()


def with_apps(p, tmp_path, apps):
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["externalApps"] = apps
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert p.api.problems == []


def images_feature(p):
    return next(f for f in p.features if isinstance(f, Images))


@pytest.mark.skipif(os.name == "nt", reason="the stand-in program is a shell script")
def test_the_catalog_hands_the_chosen_image_to_the_program(plugin, tmp_path, monkeypatch):
    p, iface, folder, _fake, _layer = plugin
    dock = p.api.image_catalog
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    # Without `externalApps`: offered nowhere.
    searched(dock)
    single, several = dock.image_actions["external"], dock.image_actions["externals"]
    assert not single.isVisible() and not several.isVisible()
    assert not p.allows(EXTERNAL_ENTRY) and images_feature(p).layer_external == []

    # One program (its folder from an environment variable): 「記録係 で開く」 under 「その他」 and in the right-click menu.
    monkeypatch.setenv("MIKAGE_TEST_BIN", str(bin_folder))
    program(bin_folder)
    with_apps(p, tmp_path, [{"label": "記録係", "path": "%MIKAGE_TEST_BIN%/viewer.sh"}])
    assert single.isVisible() and single.text() == "記録係 で開く" and not several.isVisible()
    assert single in dock.more_menu.actions() and not single.isEnabled()
    # QGIS's own environment is not handed on (here a variable in a folder taken as QGIS's).
    monkeypatch.setenv("MIKAGE_TEST_QGIS", str(tmp_path / "qgis" / "share"))
    monkeypatch.setattr(external_apps_io, "qgis_roots", lambda: [str(tmp_path / "qgis")])
    asked = []
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: asked.append(mapping.prefix) or str(folder))
    a = next(r for r in dock.records if r.id == "A")
    dock.choose([a])
    assert single.isEnabled()
    single.trigger()
    # The file as 「開く」 finds it (the NAS prefix's folder chosen first), its full path the first argument.
    assert asked == ["\\\\nas\\images"]
    assert handed(bin_folder, 1) == [f"{folder / '2026' / 'A.TIF'}|none"]
    assert dock.status.text() == "記録係 で開く: A.TIF"
    # An image at a URL, one without a place: why; the others still go.
    assert dock.open_externally(dock.external.apps[0], dock.records) == [str(folder / "2026" / "A.TIF")]
    assert len(handed(bin_folder, 2)) == 2
    assert "2 件は開けない" in dock.status.text() and "C の画像の場所が不明［E501］" in dock.status.text()
    dock.open_externally(dock.external.apps[0], [next(r for r in dock.records if r.id == "B")])
    assert dock.status.text() == "B の画像は URL（https://x.example/b.tif）。外部ソフトに渡せるファイルなし"

    # Several programs: 「外部ソフトで開く ▸ 記録係・ないソフト」; a program not there: E707, nothing started.
    with_apps(p, tmp_path, [{"label": "記録係", "path": str(bin_folder / "viewer.sh")},
                            {"label": "ないソフト", "path": str(tmp_path / "none" / "app.exe")}])
    assert several.isVisible() and not single.isVisible() and several.text() == "外部ソフトで開く"
    assert [x.text() for x in dock.external.menu.actions()] == ["記録係", "ないソフト"]
    dock.choose([a])
    dock.external.menu.actions()[1].trigger()
    assert dock.status.text() == "外部ソフトは起動不可（ないソフト。管理者に連絡: externalApps）［E707］"
    assert len(handed(bin_folder, 2)) == 2
    # A catalog without image files: none offered.
    dock.external.offer(dock.external.apps, shown=False)
    assert not several.isVisible() and not single.isVisible()


@pytest.mark.skipif(os.name == "nt", reason="the stand-in program is a shell script")
def test_a_layer_and_a_chosen_file_go_to_the_program(plugin, tmp_path, monkeypatch):
    p, iface, folder, _fake, _layer = plugin
    dock = p.api.image_catalog
    feature = images_feature(p)
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    program(bin_folder)
    with_apps(p, tmp_path, [{"label": "記録係", "path": str(bin_folder / "viewer.sh")}])
    # The raster layers' right-click menu: 「記録係 で開く」 on every raster layer.
    ours = [(a, t) for a, t in iface.layer_actions if a in feature.layer_external]
    assert [(a.text(), t) for a, t in ours] == [("記録係 で開く", QgsMapLayerType.RasterLayer)]
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    layers = dock.open_records([next(r for r in dock.records if r.id == "A")])
    assert len(layers) == 1
    iface.setActiveLayer(layers[0])
    ours[0][0].trigger()
    assert handed(bin_folder, 1) == [f"{folder / '2026' / 'A.TIF'}|none"]
    # A copy on this PC (localCopy) or a VRT MIKAGE made: the image itself.
    layers[0].setCustomProperty("mikage/copiedFrom", str(folder / "2026" / "A.TIF"))
    assert external_apps_io.layer_file(layers[0]) == str(folder / "2026" / "A.TIF")
    # A layer of a service: why, in the message bar.
    from qgis.core import QgsRasterLayer

    wms = QgsRasterLayer("type=xyz&url=https://tile.example/{z}/{x}/{y}.png", "地図", "wms")
    assert feature.open_layer_externally(feature.context.config.external_apps[0], wms) == []
    assert any("外部ソフトに渡せるファイルなし" in w.text() for w in iface.bar.items())

    # The menu's 「外部ソフトで開く…」: shown with `externalApps`, a file chosen in the window, handed over.
    assert p.allows(EXTERNAL_ENTRY)
    other = tmp_path / "other image.tif"
    other.write_bytes(b"x")
    monkeypatch.setattr(external_ui, "pick_file", lambda app, parent=None, start="": str(other))
    p.entry_action(EXTERNAL_ENTRY).trigger()
    assert handed(bin_folder, 2)[1] == f"{other}|none"
    # Several programs: picked first (none picked: nothing).
    with_apps(p, tmp_path, [{"label": "記録係", "path": str(bin_folder / "viewer.sh")}, {"label": "別", "path": "/x"}])
    assert [a.text() for a in feature.layer_external] == ["記録係", "別"]
    monkeypatch.setattr(external_ui, "pick_app", lambda apps, parent=None: None)
    assert feature.open_file_externally() == []
    # Gone from the settings file: nowhere.
    with_apps(p, tmp_path, [])
    assert not p.allows(EXTERNAL_ENTRY) and feature.layer_external == []
    assert not any(a.text() in ("記録係", "別") for a, _t in iface.layer_actions)
    QgsProject.instance().removeAllMapLayers()
