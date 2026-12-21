"""
「ENVI と連携」 (tsudo 2026-12-22, qgis_io/external_auto.py) in QGIS: ticked in the image catalog's 「開き方と表示」, the
images MIKAGE opens are handed to the program of `externalApps` by themselves; off until ticked. The program is the
script of test_qgis_external_apps.py, which writes down what it was given.
"""
import os

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402

from mikage.core.external_apps import MOST_AT_ONCE  # noqa: E402
from mikage.qgis_io import catalog_io, layer_changes  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import plugin, searched  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_external_apps import handed, images_feature, program, with_apps  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in program is a shell script")


@pytest.fixture
def linked(plugin, tmp_path, monkeypatch):  # noqa: F811
    """The plugin with one program, 「記録係」, its folder, and the catalog searched."""
    p, iface, folder, _fake, _layer = plugin
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    program(bin_folder)
    dock = p.api.image_catalog
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    with_apps(p, tmp_path, [{"label": "記録係", "path": str(bin_folder / "viewer.sh")}])
    searched(dock)
    yield p, iface, dock, folder, bin_folder
    QgsProject.instance().removeAllMapLayers()


def pump(ms):
    wait_for(lambda: False, ms)


def record(dock, image_id):
    return next(r for r in dock.records if r.id == image_id)


def nothing_more(p, bin_folder, n):
    """Nothing waits to be handed over, and the program was given `n` files so far."""
    link = images_feature(p).external_link
    assert wait_for(lambda: not link._timer.isActive()) and link._waiting == {}
    pump(300)
    out = bin_folder / "handed.txt"
    assert len(out.read_text(encoding="utf-8").splitlines() if out.exists() else []) == n


def test_an_image_opened_goes_to_the_program_ticked(linked, tmp_path):
    p, iface, dock, folder, bin_folder = linked
    box, = dock.link_boxes.boxes
    assert box.text() == "記録係 と連携" and not box.isChecked() and not dock.link_boxes.isHidden()
    file = f"{folder / '2026' / 'A.TIF'}|none"
    # Off until ticked: the image only opens here.
    layers = dock.open_records([record(dock, "A")])
    assert len(layers) == 1
    nothing_more(p, bin_folder, 0)
    # Ticked (kept on this PC, said in the closed heading): the image open already is only chosen again.
    box.setChecked(True)
    assert image_prefs.linked_apps() == ["記録係"] and "記録係 と連携" in dock.options_fold._summary
    assert dock.open_records([record(dock, "A")]) == layers
    nothing_more(p, bin_folder, 0)
    # Closed and opened again: handed over, said in the status bar (not in the message bar).
    QgsProject.instance().removeAllMapLayers()
    before = len(iface.bar.items())
    dock.open_records([record(dock, "A")])
    assert handed(bin_folder, 1) == [file]
    assert len(iface.bar.items()) == before
    # An image at a URL has no file to hand over.
    images_feature(p).external_link.opened([QgsRasterLayer("type=xyz&url=https://tile.example/{z}/{x}/{y}.png", "B", "wms")])
    nothing_more(p, bin_folder, 1)
    # Unticked: no more.
    box.setChecked(False)
    assert image_prefs.linked_apps() == [] and "連携" not in dock.options_fold._summary
    QgsProject.instance().removeAllMapLayers()
    dock.open_records([record(dock, "A")])
    nothing_more(p, bin_folder, 1)


def test_the_page_in_the_browser_hands_over_too(linked):
    p, _iface, dock, folder, bin_folder = linked
    dock.link_boxes.boxes[0].setChecked(True)
    a = record(dock, "A")
    p.feed_web.choose_folder = lambda mapping: str(folder)
    p.feed_web._together(lambda: p.feed_web._shown(p.feed_web.open_images([(dock.catalog_of(a), a)], {}), False))
    assert handed(bin_folder, 1) == [f"{folder / '2026' / 'A.TIF'}|none"]


def test_many_images_at_once_hand_over_the_first_ones_together(linked):
    p, iface, dock, folder, bin_folder = linked
    dock.link_boxes.boxes[0].setChecked(True)
    source = (folder / "2026" / "A.TIF").read_bytes()
    layers = []
    for i in range(MOST_AT_ONCE + 2):
        path = folder / f"many{i}.tif"
        path.write_bytes(source)
        layers.append(QgsRasterLayer(str(path), path.stem, "gdal"))
    with layer_changes.together():
        for layer in layers:
            catalog_io.tell_opened([layer])
        assert not images_feature(p).external_link._timer.isActive()  # (when all are open)
    got = handed(bin_folder, MOST_AT_ONCE)
    assert sorted(got) == [f"{folder / f'many{i}.tif'}|none" for i in range(MOST_AT_ONCE)]
    nothing_more(p, bin_folder, MOST_AT_ONCE)
    assert any(w.text() == "記録係 で 5 件を開く（先頭の 5 件）。残り 2 件は渡さない" for w in iface.bar.items())


def test_a_program_not_there_is_told_once(linked, tmp_path):
    p, iface, dock, _folder, _bin = linked
    with_apps(p, tmp_path, [{"label": "ないソフト", "path": str(tmp_path / "none" / "app.exe")}])
    box, = dock.link_boxes.boxes
    assert box.text() == "ないソフト と連携" and not box.isChecked()
    box.setChecked(True)

    def told():
        return [w.text() for w in iface.bar.items() if "ないソフト" in w.text()]

    for _ in range(2):
        QgsProject.instance().removeAllMapLayers()
        # The image opens all the same.
        assert len(dock.open_records([record(dock, "A")])) == 1
        assert wait_for(lambda: told())
        pump(100)
        assert told() == ["外部ソフトは起動不可（ないソフト。管理者に連絡: externalApps）［E707］"]
    # Gone from the settings file: no option, and what was ticked is nobody.
    with_apps(p, tmp_path, [])
    assert dock.link_boxes.boxes == [] and dock.link_boxes.isHidden() and images_feature(p).external_link.apps() == []


def test_unloaded_it_no_longer_listens(linked):
    p, *_rest = linked
    link = images_feature(p).external_link
    assert link.opened in catalog_io.opened_listeners
    link.close_down()
    assert link.opened not in catalog_io.opened_listeners
