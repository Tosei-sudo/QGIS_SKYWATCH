"""
The icons at the middle of the listed images' footprints (ui/catalog_icons.py; tsudo 2026-12-25: 「枠だけじゃなくその中心に
アイコンがほしい」, 「クラスタリングを外せるようにもしておいて」).
"""
import json

import pytest

pytest.importorskip("qgis.core")

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage, QPainter  # noqa: E402

from mikage.core.catalog.api import IMAGE_SIGN, OPTICAL_SIGN, RADAR_SIGN  # noqa: E402
from mikage.core.obs.api import forget_satellite_rows  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, plugin, ring, searched  # noqa: E402, F401

SATS = "https://example.com/arcgis/rest/services/Satellites/FeatureServer/0"

#: The images of the fixture: A 139.6–139.8, B 139.65–139.8, C 139.7–139.75 (their middles within 0.03° of each other).
WIDE = QgsRectangle(130, 30, 150, 40)
CLOSE = QgsRectangle(139.3, 35.3, 140.1, 35.9)


def add_far(layer):
    """An image of another place: D, 139.0–139.1, of a radar by its name."""
    import time

    layer.add({"IMG_ID": "D", "ACQ": time.time() * 1000 - 30 * DAY, "SENSOR": "TerraSAR-X", "OFF_NADIR": 30, "AZ": 90, "PATH": None},
              ring(133.0, 33.0, 133.1, 33.1))


def shown(dock):
    """The icons of the view: the images of each and its sign."""
    icons = dock.overlay.icons
    return [(sorted(dock.records[r].id for r in icon.rows), icons.sign_of(icon)) for icon in icons.icons()]


def test_icons_overlapping_are_one_and_a_click_picks_all_its_images(plugin):  # noqa: F811
    p, iface, _folder, _fake, layer = plugin
    dock = p.api.image_catalog
    add_far(layer)
    iface.canvas.setExtent(WIDE)
    searched(dock)
    assert shown(dock) == [(["A", "B", "C"], IMAGE_SIGN), (["D"], RADAR_SIGN)]
    # The click on it picks its images though their footprints are a pixel or two; Ctrl adds, and takes an icon's off together.
    unit = iface.canvas.mapUnitsPerPixel()
    dock._picked(139.7 + 5 * unit, 35.6, 0.001, False)
    assert sorted(r.id for r in dock.chosen()) == ["A", "B", "C"]
    # One id for them, above the icon.
    [label] = dock.overlay.labels
    assert label._text == f"{dock.chosen()[0].id} ほか 2 件" and label._offset_y < -11
    dock._picked(133.05, 33.05, 0.001, True)
    assert len(dock.chosen()) == 4 and len(dock.overlay.labels) == 2
    dock._picked(139.7, 35.6, 0.001, True)
    assert [r.id for r in dock.chosen()] == ["D"]
    # A part of an icon's images chosen: Ctrl takes the rest too.
    dock.choose([r for r in dock.records if r.id == "B"])
    dock._picked(139.7, 35.6, 0.001, True)
    assert sorted(r.id for r in dock.chosen()) == ["A", "B", "C"]
    # Off the icons and the footprints: nothing chosen.
    dock._picked(145, 38, 0.001, False)
    assert dock.chosen() == []


def test_the_icons_one_for_each_image_when_not_put_together(plugin):  # noqa: F811
    p, iface, *_ = plugin
    dock = p.api.image_catalog
    iface.canvas.setExtent(WIDE)
    searched(dock)
    assert dock.group_icons.isChecked() and image_prefs.group_icons() and len(shown(dock)) == 1
    dock.group_icons.setChecked(False)
    assert not image_prefs.group_icons()
    assert shown(dock) == [(["A"], IMAGE_SIGN), (["B"], IMAGE_SIGN), (["C"], IMAGE_SIGN)]
    assert "アイコンをまとめない" in dock.options_fold.title()
    dock._picked(139.7, 35.6, 0.001, False)
    assert [r.id for r in dock.chosen()] == ["A"]
    # Kept for next time; put together again.
    dock.hide()
    dock.show()
    assert len(shown(dock)) == 3
    dock.group_icons.setChecked(True)
    assert len(shown(dock)) == 1 and "まとめない" not in dock.options_fold.title()


def test_the_icons_stand_apart_closer_and_go_when_the_footprint_fills_the_map(plugin):  # noqa: F811
    p, iface, *_ = plugin
    dock = p.api.image_catalog
    iface.canvas.setExtent(WIDE)
    searched(dock)
    dock.choose([r for r in dock.records if r.id == "C"])
    [label] = dock.overlay.labels
    lifted = label._offset_y
    assert len(shown(dock)) == 1 and lifted < -11
    # The view moved, not zoomed: the same icons.
    icons = dock.overlay.icons.icons()
    iface.canvas.setExtent(QgsRectangle(131, 30, 151, 40))
    assert dock.overlay.icons.icons() is icons
    # Zoomed in, A and B fill the map: only C has one, and its id is over its footprint again.
    iface.canvas.setExtent(QgsRectangle(139.69, 35.59, 139.76, 35.66))
    assert shown(dock) == [(["C"], IMAGE_SIGN)]
    [label] = dock.overlay.labels
    assert label._offset_y == -6 and label._map_point.y() == pytest.approx(35.65)
    # C fills it too.
    iface.canvas.setExtent(QgsRectangle(139.705, 35.605, 139.745, 35.645))
    assert shown(dock) == []


def test_a_footprint_fills_the_map_as_it_is_turned(plugin):  # noqa: F811
    p, iface, _folder, _fake, layer = plugin
    dock = p.api.image_catalog
    dock.show()
    wait_for(lambda: False, 50)
    layer.rows.clear()
    # A strip from west to east, longer than the map's shorter side and shorter than its longer one.
    layer.add({"IMG_ID": "STRIP", "ACQ": 1.7e12, "SENSOR": "S1", "OFF_NADIR": 10, "AZ": 100, "PATH": None}, ring(139, 35, 140, 35.02))
    searched(dock)
    canvas = iface.canvas
    width, height = canvas.width(), canvas.height()
    unit = 1 / (0.8 * (width + height) / 2)
    canvas.setExtent(QgsRectangle(139.5 - unit * width / 2, 35 - unit * height / 2, 139.5 + unit * width / 2, 35 + unit * height / 2))
    assert canvas.mapUnitsPerPixel() == pytest.approx(unit, rel=0.1) and width != height
    along, across = (0, 90) if width > height else (90, 0)
    canvas.setRotation(along)
    assert shown(dock) == [(["STRIP"], IMAGE_SIGN)]
    canvas.setRotation(across)
    assert shown(dock) == []
    canvas.setRotation(0)


def test_an_image_opened_and_those_of_its_place_have_no_icon(plugin, monkeypatch):  # noqa: F811
    p, iface, folder, _fake, layer = plugin
    dock = p.api.image_catalog
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    dock.zoom_opened.setChecked(False)
    add_far(layer)
    iface.canvas.setExtent(WIDE)
    searched(dock)
    [opened] = dock.open_records([r for r in dock.records if r.id == "A"])
    # The wide map: only the image opened has none (its footprint is a pixel or two: the others hide nothing of it).
    assert wait_for(lambda: shown(dock) == [(["B", "C"], IMAGE_SIGN), (["D"], RADAR_SIGN)])
    # Seen as an image: those of its place have none either.
    monkeypatch.setattr("mikage.ui.catalog_icons.FILLS", 100)
    iface.canvas.setExtent(QgsRectangle(139.65, 35.55, 139.75, 35.65))
    # (C is in A, but A's middle is not in C: another place of A.)
    assert shown(dock) == [(["C"], IMAGE_SIGN), (["D"], RADAR_SIGN)]
    # Closed: they are back.
    QgsProject.instance().removeMapLayer(opened.id())
    assert wait_for(lambda: any("A" in ids for ids, _sign in shown(dock)))


def test_hidden_footprints_hide_their_icons(plugin):  # noqa: F811
    p, iface, *_ = plugin
    dock = p.api.image_catalog
    iface.canvas.setExtent(WIDE)
    searched(dock)
    dock.set_footprint_style("hidden")
    assert not dock.overlay.icons.isVisible() and not dock.group_icons.isEnabled()
    # A click finds the footprint, as before: the smallest under it.
    dock._picked(139.72, 35.62, 0.001, False)
    assert [r.id for r in dock.chosen()] == ["C"] and dock.overlay.labels == []
    dock.set_footprint_style("fill")
    assert dock.overlay.icons.isVisible() and dock.group_icons.isEnabled() and len(shown(dock)) == 1
    [label] = dock.overlay.labels
    assert label._offset_y < -11
    scene = iface.canvas.scene()
    icons = dock.overlay.icons
    dock.hide()
    assert dock.overlay is None and icons not in scene.items()


def test_the_signs_follow_the_satellite_catalogs_read_in_the_background(plugin, tmp_path):  # noqa: F811
    p, iface, _folder, fake, _layer = plugin
    forget_satellite_rows()
    sats = fake.add_layer(SATS, FakeLayer({"SAT_NAME": "esriFieldTypeString", "SENSOR_TYPE": "esriFieldTypeString",
                                           "TLE": "esriFieldTypeString"}, None))
    sats.add({"SAT_NAME": "S1", "SENSOR_TYPE": "SAR"})
    sats.add({"SAT_NAME": "S2", "SENSOR_TYPE": "光学"})
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["satelliteCatalogs"] = [{"label": "衛星", "url": SATS, "fields": {"name": "SAT_NAME", "kind": "SENSOR_TYPE", "tle": "TLE"}}]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    dock = p.api.image_catalog
    dock.group_icons.setChecked(False)
    iface.canvas.setExtent(WIDE)
    searched(dock)
    want = [(["A"], RADAR_SIGN), (["B"], RADAR_SIGN), (["C"], OPTICAL_SIGN)]
    assert wait_for(lambda: shown(dock) == want), shown(dock)
    # Read once: another search asks nothing more of them.
    asked = [url for url, _form in fake.asked if url.startswith(SATS)]
    searched(dock)
    assert shown(dock) == want and [url for url, _form in fake.asked if url.startswith(SATS)] == asked
    # Put together, A and B (SAR) with C (光学) are a picture.
    dock.group_icons.setChecked(True)
    assert shown(dock) == [(["A", "B", "C"], IMAGE_SIGN)]
    forget_satellite_rows()


def test_the_icons_are_drawn_where_the_images_are(plugin):  # noqa: F811
    """On the map as it is, in another CRS and turned: the ring's blue at the images' place, its orange once chosen."""
    p, iface, _folder, _fake, layer = plugin
    dock = p.api.image_catalog
    canvas = iface.canvas
    canvas.setExtent(WIDE)
    searched(dock)
    icons = dock.overlay.icons

    def ring_color(east: float) -> QColor:
        """The colour painted `east` pixels right of the one icon's middle."""
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        icons.paint(painter)
        painter.end()
        [icon] = icons.icons()
        at = icons.toCanvasCoordinates(icons.point_of(icon))
        return QColor.fromRgba(image.pixel(round(at.x() + east), round(at.y())))

    color = ring_color(-11)
    assert color.blue() > 180 and color.blue() > color.red() + 80
    assert ring_color(-40).alpha() == 0
    dock._picked(139.7, 35.6, 0.001, False)
    # Larger and filled: orange inside the ring.
    color = ring_color(-11)
    assert color.red() > 180 and color.red() > color.blue() + 80
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    canvas.setExtent(QgsRectangle(15000000, 4000000, 16000000, 4500000))
    canvas.setRotation(30)
    [icon] = icons.icons()
    assert len(icon.rows) == 3 and icons.point_of(icon).x() == pytest.approx(139.7 * 111319.49, rel=1e-3)
    color = ring_color(-11)
    assert color.red() > 180 and color.red() > color.blue() + 80
    canvas.setRotation(0)
