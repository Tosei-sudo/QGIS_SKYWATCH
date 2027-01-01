"""
The help's pictures of single forms and windows, made with the tests' small assemblies (mikage/tests) instead of the
whole QGIS of make_shots.py: one test_… a picture (or a few taken together), named after it with _ for -.

    xvfb-run -a -s "-screen 0 1920x1200x24 -dpi 96" env QT_QPA_PLATFORM=xcb LANG=C.UTF-8 \\
        /usr/bin/python3.12 -m pytest scripts/help_shots/forms.py -k obs_candidates

without -k: all of them. SHOTS_OUT: the folder to write in (default: mikage/help/images). Not collected by a plain
`pytest` (its name is not test_…).
"""
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

from mikage.tests.conftest import (  # noqa: F401 (the time zone; the tests' fixtures, on here too)
    names_of_the_observation_dock, no_class_question, no_thing_question, own_offline_file, text_assist_on,
)
from qgis.testing import start_app

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QEvent, QLibraryInfo, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTranslator  # noqa: E402
from qgis.PyQt.QtGui import (  # noqa: E402
    QColor, QFont, QIcon, QImage, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QRegion,
)
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QSplitter, QTabWidget, QToolButton, QWidget  # noqa: E402

from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests import test_qgis_accuracy as accuracy_tests  # noqa: E402
from mikage.tests import test_qgis_area_import as import_tests  # noqa: E402
from mikage.tests import test_qgis_building_3d_window as shape_tests  # noqa: E402
from mikage.tests import test_qgis_sar_sim as sar_tests  # noqa: E402
from mikage.tests import test_qgis_alerts as alert_tests  # noqa: E402
from mikage.tests import test_qgis_area_follow as follow_tests  # noqa: E402
from mikage.tests import test_qgis_feed_web as feed_tests  # noqa: E402
from mikage.tests import test_qgis_observations as obs_tests  # noqa: E402
from mikage.tests import test_qgis_reference_info as info_tests  # noqa: E402
from mikage.tests import test_qgis_request_approval as approval_tests  # noqa: E402
from mikage.tests import test_qgis_reviews as review_tests  # noqa: E402
from mikage.tests import test_qgis_taxonomy_import as taxonomy_tests  # noqa: E402
from mikage.tests import test_qgis_obs_organizations as org_tests  # noqa: E402
from mikage.tests import test_qgis_org_areas as area_tests  # noqa: E402
from mikage.tests import test_qgis_organizations as ledger_tests  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402

# Qt's and QGIS's own words in Japanese, as on the readers' PCs.
JAPANESE = [QTranslator(APP) for _ in range(2)]
for one, file in zip(JAPANESE, ("qtbase_ja.qm", "qgis_ja.qm")):
    folders = (QLibraryInfo.location(QLibraryInfo.LibraryLocation.TranslationsPath), "/usr/share/qt5/translations", "/usr/share/qgis/i18n")
    if any(one.load(os.path.join(folder, file)) for folder in folders):
        APP.installTranslator(one)

def fixture_of(module, name: str = "plugin"):
    """A test module's own fixture, under another name here."""
    return pytest.fixture(getattr(module, name).__wrapped__)


org_plugin = fixture_of(org_tests)

ROOT = Path(__file__).resolve().parents[2]
#: As wide as the help shows a picture (test_qgis_help.py).
WIDE = 760
ORANGE = QColor("#d9540b")
TEMP = tempfile.gettempdir() + "/pytest"


@pytest.fixture(scope="session")
def out():
    folder = Path(os.environ.get("SHOTS_OUT") or ROOT / "mikage" / "help" / "images")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ---- pictures

def picture(w: QWidget, area=None, scale: float = 2.0) -> QImage:
    """`w` (only `area` of it: a rectangle, or widgets on it) drawn at `scale`, sharper than a grab of the screen."""
    for box in w.findChildren(QDialogButtonBox):
        for b in box.buttons():
            b.setIcon(QIcon())  # (Windows shows none)
    for box in [*w.findChildren(QLabel), *w.findChildren(QLineEdit)]:  # a file made for the picture: as on a PC
        if TEMP in box.text():
            box.setText(re.sub(re.escape(TEMP) + r"\S*/", "C:/data/", box.text()))
    for _ in range(3):
        QTest.qWait(20)
    if area is None:
        rect = QRect(QPoint(0, 0), w.size())
    elif isinstance(area, QRect):
        rect = area
    else:
        rect = QRect()
        for x in area if isinstance(area, (list, tuple)) else [area]:
            rect = rect.united(QRect(x.mapTo(w, QPoint(0, 0)), x.size()))
    img = QImage(round(rect.width() * scale), round(rect.height() * scale), QImage.Format.Format_ARGB32)
    img.setDevicePixelRatio(scale)
    img.fill(w.palette().window().color())
    QWidget.render(w, img, QPoint(0, 0), QRegion(rect))  # (some docks have a render() of their own)
    img.setDevicePixelRatio(1)
    return img


def wide(img: QImage, width: int) -> QImage:
    return img if img.width() == width else img.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)


def beside(parts, gap: int = 0, back: str = "white") -> QImage:
    out = QImage(sum(p.width() for p in parts) + gap * (len(parts) - 1), max(p.height() for p in parts), QImage.Format.Format_RGB32)
    out.fill(QColor(back))
    p, x = QPainter(out), 0
    for i in parts:
        p.drawImage(x, 0, i)
        x += i.width() + gap
    p.end()
    return out


def under(parts, gap: int = 0, back: str = "white") -> QImage:
    out = QImage(max(p.width() for p in parts), sum(p.height() for p in parts) + gap * (len(parts) - 1), QImage.Format.Format_RGB32)
    out.fill(QColor(back))
    p, y = QPainter(out), 0
    for i in parts:
        p.drawImage(0, y, i)
        y += i.height() + gap
    p.end()
    return out


def padded(img: QImage, w: QWidget, by: int = 16) -> QImage:
    """The picture with `by` more pixels of the window's colour all round."""
    out = QImage(img.width() + 2 * by, img.height() + 2 * by, QImage.Format.Format_RGB32)
    out.fill(w.palette().window().color())
    p = QPainter(out)
    p.drawImage(by, by, img)
    p.end()
    return out


def words(text: str, width: int, size: int = 26, bold: bool = True, back: str = "white") -> QImage:
    """A line (or more) of the picture's own words."""
    font = QFont(APP.font().family())
    font.setPixelSize(size)
    font.setBold(bold)
    img = QImage(width, 4000, QImage.Format.Format_RGB32)
    img.fill(QColor(back))
    p = QPainter(img)
    p.setFont(font)
    box = p.drawText(QRectF(4, 4, width - 8, 3900), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), text)
    p.end()
    del box
    lines = QImage(img)
    h = next((y for y in range(img.height() - 1, 0, -1) if any(QColor(lines.pixel(x, y)) != QColor(back) for x in range(0, width, 3))), size)\
        if text else size
    return img.copy(0, 0, width, h + 8)


def framed(img: QImage, w: QWidget, on: QWidget, scale: float = 2.0, off: QPoint = QPoint(0, 0), margin: int = 4) -> QImage:
    """An orange frame round `w` on the picture of `on` (from its `off`)."""
    r = QRect(w.mapTo(on, QPoint(0, 0)) - off, w.size()).adjusted(-margin, -margin, margin, margin)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(ORANGE, 2.4 * scale))
    p.drawRoundedRect(QRectF(r.x() * scale, r.y() * scale, r.width() * scale, r.height() * scale), 4 * scale, 4 * scale)
    p.end()
    return img


def save(img: QImage, folder: Path, name: str, width: int = WIDE) -> None:
    path = folder / f"{name}.png"
    wide(img, width).convertToFormat(QImage.Format.Format_RGB888).save(str(path))
    if shutil.which("pngquant"):
        subprocess.run(["pngquant", "--force", "--quality", "70-95", "--skip-if-larger", "--output", str(path), str(path)], check=False)
    print(name, path.stat().st_size // 1024, "KB")


# ---- the observation dock on images made here

WEST, NORTH, STEP = 139.70, 35.62, 0.00001


def sea(path: Path, when: str, paint=None, columns: int = 600, rows: int = 600) -> str:
    """An 8-bit image about 1 m a pixel: a dark sea with a little noise; `paint(array)` draws on it."""
    rng = np.random.default_rng(len(path.stem))
    a = np.clip(rng.normal(26, 7, (rows, columns)), 0, 255)
    if paint is not None:
        paint(a, rng)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), columns, rows, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([WEST, STEP, 0, NORTH, 0, -STEP])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetMetadataItem("ACQUISITION_START_TIME", when)
    ds.GetRasterBand(1).WriteArray(np.clip(a, 0, 255).astype("uint8"))
    ds = None
    return str(path)


def at(column: float, row: float) -> tuple[float, float]:
    """The place of a pixel of sea()'s images."""
    return WEST + column * STEP, NORTH - row * STEP


def ship(a, rng, c: float, r: float, length: float, width: float, heading: float) -> None:
    """A bright hull, pointed at the bow."""
    y, x = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    t = np.radians(heading)
    along = (x - c) * np.sin(t) - (y - r) * np.cos(t)
    across = (x - c) * np.cos(t) + (y - r) * np.sin(t)
    half = np.where(along > length * 0.25, width / 2 * np.clip((length / 2 - along) / (length * 0.25), 0, 1), width / 2)
    hull = (np.abs(along) <= length / 2) & (np.abs(across) <= half)
    a[hull] = rng.normal(150, 18, int(hull.sum()))
    house = (np.abs(along + length * 0.36) < length * 0.07) & (np.abs(across) < width * 0.4)
    a[house] = rng.normal(225, 8, int(house.sum()))


@pytest.fixture
def desk(tmp_path):
    """desk(images, features…): the plugin with the images open; gives (plugin, iface, the observation dock, the layers)."""
    made = []

    def start(images, *features, config: dict | None = None):
        QgsProject.instance().removeAllMapLayers()
        QgsSettings().remove("mikage")
        qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
        settings.set_recorder("田中")
        if config is not None:
            (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
            settings.set_config_source(str(tmp_path / "config.json"))
        iface = FakeIface()
        p = small_plugin(iface, Observations, *features)
        p.initGui()
        made.append(p)
        layers = [QgsRasterLayer(sea(tmp_path / f"{n}.tif", when, paint), n) for n, when, paint in images]
        QgsProject.instance().addMapLayers(layers)
        iface.canvas.setDestinationCrs(layers[0].crs())
        iface.canvas.setExtent(layers[0].extent())
        dock = p.api.observation_dock
        dock.setFloating(True)
        dock.show()
        return p, iface, dock, layers

    yield start
    for p in made:
        p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def drawn(canvas, layer, rect: QgsRectangle, size: QSize) -> None:
    """The map drawn: `layer` over `rect`, the canvas of `size`."""
    canvas.window().resize(size.width() + 40, size.height() + 80)
    canvas.setFixedSize(size)
    canvas.setLayers([layer])
    canvas.setExtent(rect)
    canvas.refresh()
    canvas.waitWhileRendering()
    QTest.qWait(300)


def level(dock, text: str) -> QToolButton:
    return next(b for b in dock.kind_path_box.findChildren(QToolButton) if b.text().lstrip("？") == text and b.isVisible())


def new_form(dock, kind: str, place=None) -> None:
    dock.set_two_point(False)
    dock.set_active(True)
    dock.map_clicked(*(place or at(300, 300)), None)
    dock.choose_kind(kind.split(" > ") if kind else [])


def top(dock, last: QWidget, width: int) -> QImage:
    """The form's 基本 tab down to `last`."""
    page = dock.basic_page
    QTest.qWait(50)
    y = last.mapTo(page, QPoint(0, 0)).y() + last.height() + 8
    return wide(padded(picture(page, QRect(0, 0, page.width(), min(y, page.height()))), page), width)


def no_boxes(monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)


TAXA = [{"name": "船舶", "levels": ["大分類", "種別", "級"], "nameLabel": "艦名", "children": [
    {"name": "護衛艦", "children": [{"name": "あさぎり型"}, {"name": "むらさめ型"}, {"name": "たかなみ型"}]},
    {"name": "補給艦", "children": [{"name": "ましゅう型"}]}]}, {"name": "航空機", "children": [{"name": "哨戒機"}]}]


def test_obs_candidates(desk, out):
    p, iface, dock, layers = desk([("20261130_PORT", "2026-11-30T01:10:00Z", None)])
    assert dock.book.set_taxonomy(TAXA)
    dock.resize(330, 900)
    new_form(dock, "船舶 > 護衛艦 > あさぎり型")
    dock.cands_button.setChecked(True)
    level(dock, "むらさめ型").click()
    dock.cands_button.setChecked(False)
    save(top(dock, dock.kind_path_box, 600), out, "obs-candidates", 600)


def test_obs_activity_headings(desk, out):
    p, iface, dock, layers = desk([("20261130_PORT", "2026-11-30T01:10:00Z", None)])
    assert dock.book.set_taxonomy([{"name": n} for n in ("船舶", "航空機", "車両", "建物", "構造物", "その他")])
    p.edit_taxonomy(["船舶"])
    editor = p.docks["SatObsTaxonomy"]
    editor.setFloating(True)
    editor.resize(500, 900)
    editor.show()
    editor.activities_input.setPlainText("停止: 停泊、錨泊、接岸、漂泊、入渠\n移動: 航行、入港、出港、離岸、曳航、出渠\n"
                                         "作業: 荷役、給油、補給、整備、乗員交代、訓練、ヘリ発着、搭載艇の揚げ降ろし\nなし: 活動なし")
    editor.apply()
    dock.book.reload()
    dock.resize(330, 1000)
    for i, word in enumerate(("停泊中", "洋上補給")):
        new_form(dock, "船舶", at(100 + 60 * i, 100))
        dock.activity_input.setText(word)
        dock.submit()
    new_form(dock, "船舶")
    next(b for b in dock.chips_box.buttons() if b.text().endswith("給油")).click()
    editor.activities_input.setFixedHeight(118)
    label = editor.activities_input.parentWidget().layout().labelForField(editor.activities_input)
    above = picture(editor, [label, editor.activities_input])
    page = dock.basic_page
    below = picture(page, [dock.kind_section, dock.activity_section])
    save(under([wide(padded(above, page), WIDE), wide(padded(below, page), 660)], 14), out, "obs-activity-headings")


SHIP = "船舶 > 護衛艦"


def record(dock, name: str, kind: str, place, activity: str = "停泊") -> None:
    dock.set_two_point(False)
    dock.set_active(True)
    dock.map_clicked(*place, None)
    dock.object_input.setText(name)
    dock.choose_kind(kind.split(" > "))
    dock.activity_input.setText(activity)
    dock.submit()


def hulls(*ships):
    def paint(a, rng):
        for s in ships:
            ship(a, rng, *s)
    return paint


def test_obs_in_view(desk, out):
    ships = {"いずも": (110, 250, 60, 13, 30), "あさぎり": (170, 330, 45, 9, 300), "むらさめ": (205, 160, 48, 9, 80), "まや": (480, 470, 50, 10, 10),
             "はるさめ": (520, 90, 48, 9, 200), "たかなみ": (430, 300, 48, 9, 60), "きりしま": (540, 380, 50, 10, 120)}
    p, iface, dock, layers = desk([(f"2026100{d}_PORT", f"2026-10-0{d}T01:00:00Z", hulls(*ships.values())) for d in (1, 2)])
    offer(dock.book, SHIP)
    for name, s in ships.items():
        record(dock, name, SHIP, at(*s[:2]))
    dock.step(1)
    for name in ("まや", "はるさめ", "いずも"):
        mark = next(m for m in dock.scene().marks if name in m.label)
        dock.map_clicked(mark.lon, mark.lat, mark)
        dock.submit()
    dock.resize(470, 492)
    drawn(iface.canvas, layers[1], QgsRectangle(*at(0, 492), *at(290, 0)), QSize(290, 492))
    dock._view_settled()
    save(beside([picture(iface.canvas), picture(dock)]), out, "obs-in-view")


def test_obs_measure_carry(desk, out):
    tanker = (150, 250, 150, 26, 34)
    p, iface, dock, layers = desk([(f"2026100{d}_PORT", f"2026-10-0{d}T01:00:00Z", hulls(tanker)) for d in (1, 2)])
    offer(dock.book, "船舶 > タンカー")
    record(dock, "タンカーP", "船舶 > タンカー", at(150, 250))
    dock.step(1)
    dock.set_points(3)
    dock.resize(500, 700)
    ghost = next(m for m in dock.scene().marks if "タンカーP" in m.label)
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    QTest.qWait(50)
    said = picture(dock, [dock.carry_label, dock.absent_all_button, dock.carry_all_button, dock.status])
    dy, dx = 75 * np.cos(np.radians(34)), 75 * np.sin(np.radians(34))
    sy, sx = 13 * np.sin(np.radians(34)), 13 * np.cos(np.radians(34))
    dock.map_clicked(*at(150 - dx, 250 + dy), None)
    dock.map_clicked(*at(150 + dx, 250 - dy), None)
    dock.map_clicked(*at(150 + sx, 250 + sy), None)
    dock.form_tabs.setCurrentIndex(1)
    drawn(iface.canvas, layers[1], QgsRectangle(*at(28, 468), *at(272, 32)), QSize(244, 436))
    left = under([words("① 3 点のまま白抜きの印をクリック → 後端・前端・側面", 488), picture(iface.canvas)], 6)
    right = under([words("印をクリックしたときの案内", 1000), said, words("② 計測した値が「詳細」に入る（Enter で継続）", 1000), picture(dock.form)], 12)
    save(beside([left, right], 24), out, "obs-measure-carry")


def cloud(a, rng):
    y, x = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    d = np.hypot((x - 135) / 95, (y - 245) / 120)
    edge = np.clip((1.05 - d) * 9, 0, 1)
    a[:] = a * (1 - edge) + edge * rng.normal(238, 5, a.shape)


def test_obs_unseen_polygon(desk, out):
    p, iface, dock, layers = desk([("20261001_PORT", "2026-10-01T01:00:00Z", hulls((135, 210, 45, 9, 90), (190, 285, 45, 9, 60), (230, 130, 45, 9, 20))),
                                   ("20261002_PORT", "2026-10-02T01:00:00Z", cloud)])
    offer(dock.book, SHIP)
    for name, c, r in (("いずも", 135, 210), ("あさぎり", 190, 285), ("むらさめ", 230, 130)):
        record(dock, name, SHIP, at(c, r))
    dock.step(1)
    dock.set_area_mode(True)
    for c, r in ((130, 112), (78, 122), (30, 215), (45, 290), (100, 372), (215, 340)):
        dock.map_clicked(*at(c, r), None)
    dock.resize(440, 600)
    drawn(iface.canvas, layers[1], QgsRectangle(*at(0, 600), *at(320, 0)), QSize(320, 600))
    dock.map_hovered(*at(248, 190))
    save(beside([picture(iface.canvas), picture(dock)]), out, "obs-unseen-polygon")


SUBS = [{"name": "船舶", "levels": ["大分類", "級", "派生型"], "nameLabel": "艦名", "children": [
    {"name": "ロサンゼルス級", "children": [{"name": "前期型", "members": ["ヘレナ"]}, {"name": "改良型", "members": ["シャイアン", "アナポリス"]}]},
    {"name": "いずも型", "members": ["いずも", "かが"]}]}]


def test_obs_parent_names(desk, out):
    where = {"シャイアン": (150, 45, 100, 16, 90), "": (240, 95, 80, 13, 90), "かが": (90, 155, 110, 20, 90)}
    p, iface, dock, layers = desk([("20261130_PORT", "2026-11-30T01:10:00Z", hulls(*where.values()))])
    assert dock.book.set_taxonomy(SUBS)
    for name, s in where.items():
        record(dock, name, "船舶 > いずも型" if name == "かが" else "船舶 > ロサンゼルス級 > 改良型", at(*s[:2]))
    box, size = QgsRectangle(*at(0, 185), *at(372, 0)), QSize(372, 185)
    drawn(iface.canvas, layers[0], box, size)
    before = picture(iface.canvas)
    dock.edit_taxonomy(["船舶"])
    editor = p.docks["SatObsTaxonomy"]
    editor.setFloating(True)
    editor.resize(560, 620)
    editor.show()
    next(b for b in editor.parent_names.boxes if b.text() == "派生型").click()
    QTest.qWait(80)
    window = framed(picture(editor), editor.parent_names, editor)
    editor.apply()
    QTest.qWait(80)
    after = picture(iface.canvas)
    maps = beside([under([words("チェックする前", 744), before], 4), under([words("チェックした後", 744), after], 4)], 32)
    save(under([window, maps], 20), out, "obs-parent-names")


def known(*names: str) -> list:
    return [{"name": n, "id": f"m-{n}"} for n in names]


NAVY = [{"name": "船舶", "levels": ["大分類", "種別", "級"], "nameLabel": "艦名", "children": [
    {"name": "護衛艦", "children": [{"name": "いずも型", "members": known("いずも")}, {"name": "まや型", "members": known("まや")},
                                 {"name": "むらさめ型", "members": known("むらさめ", "はるさめ")}, {"name": "たかなみ型", "members": known("たかなみ")}]},
    {"name": "補給艦", "children": [{"name": "ましゅう型", "members": known("おうみ")}]}]},
    {"name": "航空機", "children": [{"name": "哨戒機"}]}, {"name": "車両"}]


def test_obs_org_filter(org_plugin, out):
    p, fake, dock = org_plugin
    assert dock.book.set_taxonomy(NAVY)
    org_tests.linked(p, fake, *[("ORG-SAMPLE02", org_tests.MEMBER, f"m-{n}", n) for n in ("いずも", "まや", "むらさめ", "はるさめ", "おうみ")])
    dock.setFloating(True)
    dock.resize(330, 900)
    dock.show()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind([])
    org_tests.choose_org(dock, "第1支援群")
    dock.choose_kind(["船舶", "護衛艦"])
    save(top(dock, dock.kind_path_box, 560), out, "obs-org-filter", 560)


RAIL = {"shape": "rail", "at": [30, 24, 270, 24], "ends": ["陸側", "海側"], "length": 240, "stops": [["格納位置", 0], ["中央", 50]], "arm": 46,
        "rest": 90, "states": ["稼働", "停止"]}
YARD = {"outline": [[0, 0], [300, 0], [300, 140], [0, 140]], "parts": [
    {"id": "bed", "name": "船台", "shape": "rect", "at": [40, 52, 180, 44]},
    {"id": "gate", "name": "門", "states": ["開", "閉"], "shape": "rect", "at": [284, 44, 14, 56]},
    {"id": "c1", "name": "クレーン 1", "stand": 20, **RAIL}, {"id": "c2", "name": "クレーン 2", "stand": 65, **RAIL},
    {"id": "roof", "name": "移動屋根", "shape": "rail", "at": [30, 118, 200, 118, 262, 104], "body": [70, 20], "stand": 50, "ends": ["閉", "開"]}]}


def test_obs_rail_form(out):
    from mikage.core.obs.parts import PartValue, plan_of
    from mikage.ui.part_editor import PartsEditor

    before = [PartValue("gate", "門", "閉"), PartValue("c1", "クレーン 1", "停止", 90.0, None, 0.0), PartValue("c2", "クレーン 2", "停止", 90.0, None, 30.0)]
    now = [PartValue("gate", "門", "閉"), PartValue("c1", "クレーン 1", "停止", 90.0, None, 0.0), PartValue("c2", "クレーン 2", "稼働", 45.0, None, 65.0),
           PartValue("roof", "移動屋根", "", None, None, 80.0)]
    editor = PartsEditor()
    editor.show_for(plan_of(YARD), now, "造船ドック", before, "12-20", "前")
    editor.resize(400, 580)
    editor.show()
    editor.choose("c2")
    save(padded(picture(editor), editor, 12), out, "obs-rail-form", 400)


# ---- 組織・共有の関心地域

ledger_plugin = fixture_of(ledger_tests)
plugin = fixture_of(feed_tests)
org = fixture_of(area_tests, "org")


def test_org_dock_links_field(ledger_plugin, out):
    from qgis.PyQt.QtCore import QDate

    p, fake, _iface = ledger_plugin
    dock = ledger_tests.org_dock(p, "ORG-SAMPLE01")
    dock.setFloating(True)
    dock.resize(440, 760)
    QTest.qWait(100)
    save(picture(dock), out, "org-dock", 440)
    dock.below.setChecked(True)
    tabs = next(t for t in dock.findChildren(QTabWidget) if t.isAncestorOf(dock.links))
    tabs.setCurrentIndex(tabs.count() - 1)
    dock.links.setCurrentItem(dock.links.topLevelItem(2).child(0))
    dock.resize(440, 640)
    save(picture(dock, tabs), out, "org-links", 396)
    buildings = p.docks["SatObsBuildings"]
    buildings.setFloating(True)
    buildings.resize(440, 900)
    buildings.show()
    buildings.show_building("BLD-0001")
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-0001")
    field = buildings.org_field
    dialog = field.add(p.org_ledger.book.find("ORG-SAMPLE04"))
    dialog.kind.setCurrentText("管理")
    dialog.start_on.setChecked(True)
    dialog.start.setDate(QDate(2025, 4, 1))
    dialog._save()
    assert wait_for(lambda: field.list.count() == 2)
    save(picture(buildings, buildings.org_box), out, "org-field", 420)


SHARED = [("横須賀港", "NA-000101", "両方", "PORT-NAVAL", "", "", (139.65, 35.27, 139.69, 35.31)), ("長浦", "", "関心地域", "PORT-NAVAL", "", "#dc2626", (139.62, 35.30, 139.64, 35.32)),
          ("厚木", "NA-000102", "関心地域", "AIR", "JP", "", (139.43, 35.44, 139.47, 35.47)), ("木更津", "NA-000103", "関心地域", "AIR", "JP", "", (139.89, 35.38, 139.93, 35.41)),
          ("館山", "NA-000104", "両方", "AIR", "JP", "", (139.81, 34.97, 139.85, 35.00)), ("猿島", "NA-000105", "関心地域", "ISLAND", "", "", (139.69, 35.28, 139.70, 35.29))]


@pytest.fixture
def shared(org):
    p, iface, places, categories, fake = org
    places.rows.clear()
    categories.rows.clear()
    for i, (key, name, color, parent) in enumerate((("PORT", "港湾", "#0ea5e9", ""), ("PORT-NAVAL", "軍港", "", "PORT"), ("AIR", "空港", "#a855f7", ""),
                                                    ("ISLAND", "島しょ", "#16a34a", ""))):
        categories.add({"CATEGORY_ID": key, "CATEGORY_NAME": name, "SORT_ORDER": i, "COLOR": color or None, "PARENT_ID": parent or None, "ACTIVE": 1})
    for name, no, use, category, country, color, b in SHARED:
        places.add({"NAME": name, "NAMED_AREA_ID": no or None, "AREA_USE": use, "CATEGORY_ID": category, "COUNTRY_CODE": country or None, "COLOR": color or None,
                    "ACTIVE": 1}, area_tests.box(*b))
    return p, iface, places, categories, fake


def test_org_bulk_import(shared, tmp_path, out):
    p, _iface, places, _c, _fake = shared
    dock, panel = area_tests.panel_of(p)
    dock.setFloating(True)
    dock.resize(440, 640)
    air = next(panel.tree.topLevelItem(i) for i in range(panel.tree.topLevelItemCount()) if panel.tree.topLevelItem(i).text(0).startswith("空港"))
    panel.tree.clearSelection()
    air.setSelected(True)
    QTest.qWait(100)
    save(picture(dock), out, "org-bulk-tab", 440)
    panel.buttons["bulk"].click()
    d = panel.bulk_dialog
    d.tick("category", "AIR")
    d.tick("ownerGroup", "第2班")
    d.tick("priority", 200)
    d.tick("note", ("2026-12 見直し", True))
    d.resize(460, 480)
    save(picture(d), out, "org-bulk", 460)
    d.close()
    file = tmp_path / "港湾施設_2026.geojson"
    P = import_tests.polygon
    rows = [({"名称": "横須賀港", "管理番号": "NA-000101", "備考": "", "区分": "軍港", "担当": "第1班"}, P(139.65, 35.27, 139.69, 35.31)),
            ({"名称": "厚木", "管理番号": "NA-000102", "備考": "滑走路 1 本", "区分": "空港", "担当": "第2班"}, P(139.43, 35.44, 139.47, 35.47)),
            ({"名称": "長浦", "管理番号": None, "備考": "", "区分": "軍港", "担当": ""}, P(139.62, 35.30, 139.64, 35.32)),
            ({"名称": "久里浜", "管理番号": None, "備考": "", "区分": "港湾（民間）", "担当": "第1班"}, P(139.71, 35.22, 139.73, 35.24)),
            ({"名称": "三笠", "管理番号": None, "備考": "", "区分": "港湾", "担当": ""}, P(139.67, 35.28, 139.68, 35.29)),
            ({"名称": "浦賀水道", "管理番号": None, "備考": "", "区分": "", "担当": ""}, P(139.75, 35.15, 139.80, 35.20)),
            ({"名称": "浦賀水道", "管理番号": None, "備考": "", "区分": "", "担当": ""}, P(139.72, 35.05, 139.78, 35.12)),
            ({"名称": "観音崎灯台", "管理番号": None, "備考": "", "区分": "", "担当": ""}, {"type": "Point", "coordinates": [139.745, 35.256]})]
    d = import_tests.open_import(panel)
    assert d.choose_file(import_tests.write_geojson(file, rows))
    d.try_button.click()
    assert wait_for(lambda: d.plan is not None)
    d.resize(760, 790)
    save(picture(d), out, "org-import")
    d.close()


# ---- 点検・記録の確認

def test_quality_check(desk, out):
    from dataclasses import replace

    from mikage.core.obs.self_check import check_image
    from mikage.ui.obs_check_dialog import CheckDialog

    p, iface, dock, layers = desk([(f"2026120{d}_PORT", f"2026-12-0{d}T01:00:00Z", None) for d in (3, 4)])
    book = dock.book
    tree = [{"name": "船舶", "children": [{"name": "護衛艦"}, {"name": "補給艦"}]}, {"name": "航空機", "children": [{"name": "輸送機"}]}]
    assert book.set_taxonomy(tree)
    record(dock, "おうみ", "船舶 > 補給艦", at(500, 100))
    dock.step(1)
    record(dock, "ましゅう", "船舶 > 補給艦", at(100, 100))
    record(dock, "ましゅう", "船舶 > 補給艦", at(300, 100))
    record(dock, "あさぎり", SHIP, at(100, 300))
    record(dock, "護衛艦（艦名不明）", SHIP, at(106, 300))
    record(dock, "おおすみ", "航空機 > 輸送機", at(300, 300))
    rows = {o.object_name: o for o in book.here()}
    twice = [o for o in book.here() if o.object_name == "ましゅう"]
    records = [replace(o, object_id=twice[0].object_id) if o.object_name == "ましゅう" else replace(o, recorded_by="鈴木") if "不明" in o.object_name
               else replace(o, read_kind="船舶") if o.object_name == "おおすみ" else o for o in book.here()]
    assert rows
    image = book.current
    result = check_image(image.id, "WV03_1204_横須賀", records, lambda who: who != "鈴木", carried=book.carried(), taxonomy=book.taxonomy())
    d = CheckDialog(result, dock)
    d.resize(640, 330)
    d.show()
    d.findings.setCurrentRow(1)
    save(picture(d), out, "quality-check", 640)


bare = fixture_of(obs_tests, "bare")


def test_quality_review(bare, tmp_path, out):
    from mikage.core.obs.reviews import DEFAULT_REVIEW_FIELDS

    p, iface, dock, _ = bare
    records, reviews, work = review_tests._setup(p, dock, tmp_path)
    tree = [("ましゅう", "船舶 > 補給艦"), ("ましゅう 2", "船舶 > 補給艦"), ("あさぎり", SHIP), ("おおすみ", "航空機 > 輸送機")]
    offer(dock.book, *{k for _n, k in tree})
    ids = [dock.book.add(139.7 + i / 100, 35.6, object=n, kind=k, activity="停泊").id for i, (n, k) in enumerate(tree)]
    records.rows[1]["attributes"]["OBJECT_NAME"] = "ましゅう"
    records.rows[-1]["attributes"]["READ_KIND"] = "船舶"
    dock.book.reload()
    assert wait_for(lambda: dock.book.loaded and not dock._running and not dock._queue)

    def sent(area: str, who: str, minute: int, **more) -> None:
        when = int(time.mktime((2026, 12, 15, 10, minute, 0, 0, 0, -1)) * 1000)
        values = {"id": f"RV-{minute}", "imageId": "IMG1", "imageName": "WV03_1204_横須賀", "areaName": area, "subject": who, "state": "確認待ち",
                  "submittedAt": when, "records": json.dumps(ids), **more}
        reviews.add({DEFAULT_REVIEW_FIELDS[k]: v for k, v in values.items()})

    sent("仮想地域（ましゅう 付近）", "田中", 12,
         checkNotes="点検: 同じ対象物を 2 回 1 件、他の人の記録と重複 1 件、前の画像の対象物が未処理 1 件、判読と矛盾 1 件。理由: 2 隻並んで停泊")
    sent("浦賀水道", "佐藤", 5)
    sent("外部判読 検出A", "検出A", 4)
    next(x for x in p.actions if x.objectName() == "SatObsReviews").trigger()
    d = dock._reviews_dialog
    assert wait_for(lambda: d.table.rowCount() == 3)
    d.table.selectRow(next(i for i in range(3) if "ましゅう" in d.table.item(i, 0).text()))
    assert wait_for(lambda: d.records.rowCount() == 4)
    d.note_input.setText("おおすみの種別を確認してください")
    d.resize(760, 560)
    save(picture(d), out, "quality-review")
    d.close()


# ---- 取り込みの画面

info_plugin = fixture_of(info_tests)
alert_plugin = fixture_of(alert_tests)
backups = fixture_of(taxonomy_tests, "backups")


def test_ref_import(info_plugin, out):
    p, iface, infos, links, tmp_path = info_plugin
    for name, no in (("横須賀港", 4), ("横須賀市", 5), ("大湊", 6), ("大湊", 7), ("浦賀水道", 8)):
        p.named_layer.add({"NAME": name, "NAMED_AREA_ID": f"NA-{no:06}", "ACTIVE": 1, "AREA_USE": "地名"}, info_tests.box(139.6, 35.2, 139.7, 35.3))
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and info_tests.idle(dock))
    path = tmp_path / "航行警報_2026-11.json"
    rows = [("浦賀水道で射撃訓練", "2026-11-28T09:00", "浦賀水道", 139.775, 35.21), ("横須賀新港で浚渫工事", "2026-11-29T08:00", "横須賀新港", None, None),
            ("久里浜沖で潜水作業", "2026-11-29T10:00", "久里浜沖", 139.74, 35.21), ("大湊で掃海訓練", "2026-11-30T09:00", "大湊", None, None),
            ("横須賀新港で岸壁工事", "2026-11-30T13:00", "横須賀新港", None, None)]
    path.write_text(json.dumps({"infos": [{"title": t, "time": w, "area": a, **({"lon": x, "lat": y} if x else {})} for t, w, a, x, y in rows]},
                               ensure_ascii=False), encoding="utf-8")
    d = dock.open_import(str(path))
    assert wait_for(lambda: d.plan is not None and info_tests.idle(dock))
    d.resize(900, 690)
    save(picture(d), out, "ref-import-01-dialog")
    d.area_table.selectRow(next(i for i in range(d.area_table.rowCount()) if d.area_table.item(i, 0).text() == "久里浜沖"))
    new = d.make_chosen()
    new.resize(480, 400)
    save(picture(new), out, "ref-import-02-new-area", 480)
    new.close()
    d.close()


def test_tax_01_dialog(alert_plugin, backups, out):
    p, _iface, dock, tmp_path = alert_plugin
    assert dock.book.set_taxonomy(list(taxonomy_tests.EXISTING))
    d = taxonomy_tests.opened(p, dock)
    assert d.choose_file(taxonomy_tests.sample_csv(tmp_path / "分類一覧.csv"))
    assert d.try_run()
    d.resize(760, 1060)
    save(picture(d), out, "tax-01-dialog")
    d.close()


# ---- 撮像依頼

approval_plugin = fixture_of(approval_tests)
follow_plugin = fixture_of(follow_tests)


def test_request_approval(approval_plugin, out):
    p, fake, user = approval_plugin
    user["name"] = "kacho"
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None)
    d = p.open_request_approvals()
    assert wait_for(lambda: dock.task is None and len(d.rows) == 2)
    d.table.selectRow(1)
    d.resize(760, 500)
    save(picture(d), out, "request-approval")
    d.close()


def test_request_notices(approval_plugin, out):
    from mikage.ui.request_feed import RequestFeed

    p, fake, user = approval_plugin
    now = time.time() * 1000
    for rid, name, action, note, who in (("R-3", "横浜", "申請", "", "tsudo"), ("R-1", "東京湾", "申請", "", "tsudo"),
                                         ("R-3", "横浜", "差し戻し", "範囲が広い。港の中のみに変更", "kacho"), ("R-1", "東京湾", "承認", "", "kacho")):
        now += 1000
        fake.layers[approval_tests.LOG].add({"APPROVAL_ID": f"{rid}-{action}", "REQ_ID": rid, "REQ_NAME": name, "REQUEST_GROUP": "第1課", "ACTION": action, "ACTOR": who,
                                             "ACTED_AT": now - 60000, "NOTE": note})
    row = next(r for r in fake.layers[approval_tests.LEDGER].rows if r["attributes"]["REQ_ID"] == "R-3")
    row["attributes"]["STATUS"] = "差し戻し"
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None)
    feed = RequestFeed(p.context)
    feed.requests_dock = lambda: dock
    feed.watched = lambda: False
    feed.set_active(True)
    assert wait_for(lambda: not feed._polling and len(feed.rows) == 2)
    feed.resize(760, 250)
    feed.show()
    feed.table.selectRow(0)
    save(picture(feed), out, "request-notices")
    feed.close_down()


def test_req_12_area_follow(follow_plugin, out):
    p, places, ledger, _history, changes = follow_plugin
    requests = p.api.requests
    follow_tests.make_request(p)
    follow_tests.make_request(p, follow=False)
    panel = follow_tests.panel_of(p)
    follow_tests.redraw(panel, "横須賀港", [follow_tests.BIGGER])
    panel.save()
    assert wait_for(lambda: getattr(requests, "follow_dialog", None) is not None and requests.task is None)
    d = requests.follow_dialog
    d.resize(760, 260)
    save(picture(d), out, "req-12-area-follow")
    d.close()


# ---- 平面図の編集

def press(canvas, points) -> None:
    """The left button down at the first point and the pointer led along the others, still held."""
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    for i, at in enumerate(points):
        kind = QEvent.Type.MouseMove if i else QEvent.Type.MouseButtonPress
        APP.sendEvent(canvas, QMouseEvent(kind, QPointF(at), none if i else left, left, Qt.KeyboardModifier.NoModifier))


def plan_editor(*args, high: int = 640, **more):
    from mikage.core.obs.parts import STATE_SETS
    from mikage.ui.plan_editor import PlanEditorDialog

    plan, title, front, template, *photos = args
    d = PlanEditorDialog(plan, title, front, template, list(STATE_SETS), *photos, **more)
    d.resize(1060, high)
    d.show()
    QTest.qWait(40)
    return d


def hull_from_above() -> QPainterPath:
    h = QPainterPath()
    h.moveTo(800, 315)
    h.lineTo(70, 300)
    h.cubicTo(55, 260, 55, 160, 70, 120)
    h.lineTo(800, 105)
    h.cubicTo(960, 105, 1080, 160, 1140, 210)
    h.cubicTo(1080, 262, 960, 315, 800, 315)
    return h


def ship_from_above() -> QPixmap:
    photo = QPixmap(1200, 420)
    photo.fill(QColor("#33505f"))
    p = QPainter(photo)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    rng = random.Random(3)
    for _ in range(900):
        p.setPen(QColor(255, 255, 255, rng.randint(6, 26)))
        x, y = rng.randint(0, 1200), rng.randint(0, 420)
        p.drawLine(x, y, x + rng.randint(4, 22), y + 1)
    p.setPen(QPen(QColor("#d9dcd8"), 5))
    p.setBrush(QColor("#8d5a4a"))
    p.drawPath(hull_from_above())
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#e9e7df"))
    p.drawRect(100, 140, 120, 142)
    p.setBrush(QColor("#b9b39f"))
    for i in range(4):
        p.drawRect(270 + i * 150, 150, 112, 120)
    p.end()
    return photo


def test_obs_outline_pen(out):
    from mikage.ui import plan_editor as ped

    d = plan_editor(None, "船舶 > 貨物船", "船首", "ship", [("参考写真 1", ship_from_above())])
    d.photo_select.setCurrentIndex(1)
    d.tool_buttons[ped.PEN].click()
    QTest.qWait(20)
    c = d.canvas
    x0, y0, x1, _ = c.underlay_box()
    k = (x1 - x0) / 1200
    rng, off, points = random.Random(5), [0.0, 0.0], []
    for i in range(255):  # (of 300 round the ship: still drawing)
        q = hull_from_above().pointAtPercent(i / 299)
        off = [o * .85 + rng.uniform(-.35, .35) for o in off]
        at = c.to_px(x0 + q.x() * k, y0 + q.y() * k)
        points.append(QPointF(at.x() + off[0], at.y() + off[1]))
    press(c, points)
    save(picture(d), out, "obs-outline-pen")


def test_obs_outline_add(out):
    from mikage.core.obs.parts import plan_of
    from mikage.ui import plan_editor as ped

    hangar = {"outline": [[0, 0], [200, 0], [200, 100], [0, 100]], "parts": [
        {"id": "a", "name": "大扉", "states": ["開", "閉"], "shape": "rect", "at": [186, 18, 28, 64]},
        {"id": "b", "name": "天窓", "states": ["開", "閉"], "shape": "rect", "at": [60, 26, 66, 44]}]}
    d = plan_editor(plan_of(hangar), "建物 > 格納庫", "前", "building")
    d.choose("")
    d.tool_buttons[ped.BOX].click()
    d.mode_buttons["add"].click()
    QTest.qWait(20)
    press(d.canvas, [d.canvas.to_px(*at) for at in ((1, 84), (50, 120), (92, 160))])
    save(picture(d), out, "obs-outline-add")


def test_obs_rail_plan(out):
    from mikage.core.obs.parts import plan_of

    rail = {"shape": "rail", "at": [30, 24, 270, 24], "ends": ["陸側", "海側"], "length": 240, "stops": [["格納位置", 0], ["中央", 50]],
            "arm": 46, "rest": 90, "states": ["稼働", "停止"]}
    yard = {"outline": [[0, 0], [300, 0], [300, 140], [0, 140]], "parts": [
        {"id": "bed", "name": "船台", "shape": "rect", "at": [40, 52, 180, 44]},
        {"id": "gate", "name": "門", "states": ["開", "閉"], "shape": "rect", "at": [284, 44, 14, 56]},
        {"id": "c1", "name": "クレーン 1", "stand": 20, **rail}, {"id": "c2", "name": "クレーン 2", "stand": 65, **rail},
        {"id": "roof", "name": "移動屋根", "shape": "rail", "at": [30, 118, 200, 118, 262, 104], "body": [70, 20], "stand": 50, "ends": ["閉", "開"]}]}
    d = plan_editor(plan_of(yard), "建物 > 造船ドック", "前", "building", high=740)
    d.choose("c2")
    d.canvas.refit()
    save(picture(d), out, "obs-rail-plan")


def test_obs_member_plan(out):
    from mikage.core.obs.parts import plan_of
    from mikage.ui.plan_editor import PLAN_TEMPLATES

    def hatch(i: str, x: int, name: str, across: int = 34) -> dict:
        return {"id": i, "name": name, "states": ["開", "閉", "半開"], "shape": "rect", "at": [x, 26, across, 48]}

    crane = {"id": "crane", "name": "クレーン", "states": ["起立", "格納"], "shape": "turn", "at": [190, 50, 44], "rest": 270}
    house = {"id": "house", "name": "居住区", "shape": "rect", "at": [14, 18, 36, 64]}
    outline = [list(p) for p in PLAN_TEMPLATES["ship"][1]]
    one, two = hatch("h1", 196, "ハッチ 1"), hatch("h2", 150, "ハッチ 2")
    kind = {"outline": outline, "parts": [house, one, two, hatch("h3", 104, "ハッチ 3"), hatch("h4", 60, "ハッチ 4"), crane]}
    own = {"outline": outline, "parts": [house, one, two, hatch("h4", 72, "ハッチ 4", 50), {**crane, "rest": 90},
                                         {"id": "side", "name": "サイドランプ", "states": ["開", "閉"], "shape": "rect", "at": [60, 2, 30, 10]}]}
    d = plan_editor(plan_of(own), "うみかぜ", "船首", "ship", base=plan_of(kind), base_name="船舶 > 貨物船 > しらなみ型", high=740)
    d.choose("h4")
    d.canvas.refit()
    save(picture(d), out, "obs-member-plan")


# ---- 建物の立体・SAR シミュレーション

shape_plugin = fixture_of(shape_tests)
sar_plugin = fixture_of(sar_tests)


def test_bld_3d_edit(shape_plugin, out):
    p, _fake, _iface = shape_plugin
    w = shape_tests.opened(shape_tests.open_dock(p), "BLD-0001")
    w.resize(1000, 580)
    save(picture(w), out, "bld-3d-edit")
    w.close()


def test_sar_sim_dock(sar_plugin, out):
    from types import SimpleNamespace

    from mikage.core.training import sample

    p, _fake, _iface, _tmp = sar_plugin
    dock = p.docks["SatObsSarSim"]
    p.ports.sar_sim().from_opportunity(SimpleNamespace(incidence=35.0, azimuth=100.0), "ICEYE-X2 12/09 10:31", tuple(sample._sight_at(0, 0)))
    dock.bounces.setValue(3)
    dock.run()
    assert wait_for(lambda: dock.task is None, 300000), dock.status.text()
    dock.setFloating(True)
    dock.resize(380, 440)
    save(picture(dock), out, "sar-sim-dock", 380)


# ---- AI 検出の精度評価

accuracy = fixture_of(accuracy_tests, "provider")
FLEET = (("船舶 > 貨物船", 120, .95, .20), ("船舶 > タンカー", 90, .86, .24), ("船舶 > 漁船", 67, .88, .22), ("船舶 > コンテナ船", 50, .82, .24),
         ("船舶 > 旅客船・フェリー", 37, .89, .21), ("航空機 > 旅客機", 28, .78, .24), ("航空機 > 小型機", 21, .71, .32),
         ("航空機 > ヘリコプター", 16, .75, .30), ("車両 > トラック", 12, .75, .30), ("車両 > 乗用車", 12, .66, .38), ("車両 > バス", 12, .42, .58))


def judged_report(fleet, images: int, path: Path, name: str, **more) -> Path:
    """The report of made-up detections against made-up records: of each class so many records, the share found, the share of false ones."""
    rng = random.Random(7)
    records, found, n = [], [], 0
    for kind, count, hit, false in fleet:
        for i in range(count):
            n += 1
            x, y, image = (n % 40) * 120, (n // 40) * 120, f"IMG{n % images + 1}"
            records.append(accuracy_tests.record(f"r{n}", image, x + 30, y + 6, kind, length=60.0, width=12.0, heading=90.0))
            if rng.random() < hit:
                shift = rng.uniform(0, 14)
                found.append((accuracy_tests.rect(x + shift, y + rng.uniform(0, 2), 60, 12), kind, min(.99, rng.gauss(.78, .13)), image))
            if rng.random() < false:
                found.append((accuracy_tests.rect(x + 20, y + 60, 60, 12), kind, max(.06, min(.97, rng.gauss(.46, .16))), image))
    for i in range(8 if images > 1 else 0):  # (what counts as no right answer, said in the notes)
        records.append(accuracy_tests.record(f"x{i}", "IMG1", i * 120, 9000, fleet[0][0], **({"present": False} if i < 3 else {"quantity": 4})))
    from mikage.processing_provider import train_algorithm

    book = accuracy_tests.Book(records)
    book.label = "共有"
    train_algorithm.set_book(lambda: book)
    layer = accuracy_tests.layer([(g, {"class": k, "score": s, "image_id": i}) for g, k, s, i in found], fields=accuracy_tests.DETECTION_FIELDS, name=name)
    notes = accuracy_tests.Notes()
    _results, ok, _context = accuracy_tests.run({"DETECTIONS": layer.id(), "SCORE_FIELD": "score", "REPORT": str(path), **more}, notes)
    assert ok, notes.errors
    return path


BROWSER = """
const { chromium } = require('playwright');
(async () => {
  const [page_, shot, pdf, width] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(width), height: 800 }, deviceScaleFactor: 2 });
  await page.goto('file://' + page_);
  if (shot) await page.screenshot({ path: shot, fullPage: true });
  if (pdf) await page.pdf({ path: pdf, preferCSSPageSize: true, printBackground: true });
  await browser.close();
})();
"""


def browsed(html: Path, tmp_path: Path, shot: str = "", pdf: str = "", width: int = 760) -> None:
    script = tmp_path / "browser.cjs"
    script.write_text(BROWSER, encoding="utf-8")
    subprocess.run(["node", str(script), str(html), shot, pdf, str(width)], check=True)


def test_ai_accuracy_report(accuracy, tmp_path, out):
    few = (("船舶 > 貨物船", 9, .9, .4), ("船舶 > タンカー", 6, .7, .2), ("船舶 > 支援船", 4, .5, .5))
    html = judged_report(few, 1, tmp_path / "report.html", "物体検出（ships-v3）")
    browsed(html, tmp_path, shot=str(tmp_path / "report.png"))
    save(QImage(str(tmp_path / "report.png")), out, "ai-accuracy-report")


def test_ai_accuracy_print(accuracy, tmp_path, out):
    html = judged_report(FLEET, 12, tmp_path / "report.html", "物体検出 WV03_20261214_0132 船舶・航空機・車両", MIN_SCORE=0.05)
    browsed(html, tmp_path, pdf=str(tmp_path / "report.pdf"))
    subprocess.run(["pdftoppm", "-r", "150", "-png", str(tmp_path / "report.pdf"), str(tmp_path / "page")], check=True)
    (page,) = tmp_path.glob("page*.png")
    save(QImage(str(page)), out, "ai-accuracy-print", 642)


def test_ai_accuracy_dialog(accuracy, out, monkeypatch):
    from qgis.core import QgsApplication
    from qgis.utils import iface as _none  # noqa: F401 (QGIS's own import, before Processing's)

    monkeypatch.syspath_prepend(os.path.join(QgsApplication.pkgDataPath(), "python", "plugins"))
    from processing.gui.AlgorithmDialog import AlgorithmDialog

    layer = accuracy_tests.layer([], fields=accuracy_tests.DETECTION_FIELDS, name="物体検出（ships-v3）", crs="EPSG:4326")
    d = AlgorithmDialog(QgsApplication.processingRegistry().algorithmById("mikage:detection_accuracy").create())
    d.setParameters({"DETECTIONS": layer.id(), "SCORE_FIELD": "score"})
    d.resize(760, 820)
    d.show()
    splitter = d.findChild(QSplitter)
    splitter.setSizes([splitter.width(), 0])  # the explanation at the right folded
    save(picture(d), out, "ai-accuracy-dialog")
    d.close()



def test_ai_train_dialog(accuracy, out, tmp_path, monkeypatch):
    import types

    import qgis.utils
    from qgis.core import QgsApplication

    monkeypatch.syspath_prepend(os.path.join(QgsApplication.pkgDataPath(), "python", "plugins"))
    from processing.gui.AlgorithmDialog import AlgorithmDialog

    # (MIKAGE for AI as it is seen from here: what it offers, docs/features/ai.md 「学習の方法を足す入口」)
    trainer = types.SimpleNamespace(api=1, key="libreyolo26", label="LibreYOLO26（回転矩形、MIKAGE for AI）", tiles=(640, 1024))
    monkeypatch.setitem(qgis.utils.plugins, "mikage_for_ai", types.SimpleNamespace(mikage_trainers=lambda: [trainer]))
    d = AlgorithmDialog(QgsApplication.processingRegistry().algorithmById("mikage:train_detector").create())
    d.setParameters({"NETWORK": 2, "TILE": [str(t) for t in d.algorithm()._tiles].index("640")})
    d.resize(760, 860)
    d.show()
    splitter = d.findChild(QSplitter)
    splitter.setSizes([splitter.width(), 0])  # the explanation at the right folded
    save(picture(d), out, "ai-train-dialog")
    d.close()

# ---- 設定ファイルの作成ツール（ブラウザ）

CONFIG = {
    "imageCatalogs": [{"label": "画像カタログ", "url": "https://gis.example.co.jp/arcgis/rest/services/MIKAGE/FeatureServer/1"}],
    "satelliteCatalogs": [{"label": "衛星カタログ", "url": "https://gis.example.co.jp/arcgis/rest/services/MIKAGE/FeatureServer/60",
                           "fields": {"name": "SAT_NAME"}}],
    "sensorCatalogs": [{"label": "モード", "url": "https://gis.example.co.jp/arcgis/rest/services/MIKAGE/FeatureServer/61", "fields": {"name": "MODE_NAME"}}],
}
ANSWERS = {
    "state": {"config": CONFIG, "mikage": "0.4.0", "page": "https://gis.example.co.jp/portal/home/item.html?id=0", "problem": "",
              "now": {"number": 12, "shown": "第 12 版（2027-01-12 09:30）", "by": "hana", "memo": "衛星の表を入れ替え", "needs": ""},
              "history": [{"number": 11, "shown": "第 11 版（2026-12-20 14:05）", "by": "hana", "memo": "", "needs": ""}]},
    "problems": {"problems": [], "files": [{"path": "schemas/order.json", "from": "now"}]},
    "check": {"results": [{"name": "画像カタログ", "url": "", "level": "OK", "findings": []}, {"name": "衛星カタログ", "url": "", "level": "OK", "findings": []},
                          {"name": "satelliteModes", "url": "", "level": "注意",
                           "findings": [{"level": "注意", "text": "属性 IS_DEFAULT なし（役割 primary、その項目を使う機能が動作しない）"}]}]},
}
PUBLISH = """
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const [tool, answers_, shot] = process.argv.slice(2);
  const answers = JSON.parse(fs.readFileSync(answers_, 'utf8'));
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1000, height: 733 }, deviceScaleFactor: 2 });
  await page.route('http://mikage.example/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/').pop();
    if (path in answers) return route.fulfill({ json: answers[path] });
    return route.fulfill({ contentType: 'text/html; charset=utf-8', body: fs.readFileSync(tool, 'utf8').replace('<html', '<html data-mikage="1"') });
  });
  await page.goto('http://mikage.example/');
  await page.waitForFunction('portal !== null');
  await page.evaluate(`{
    const next = structuredClone(state);
    next.satelliteCatalogs[0].fields.satId = "SAT_ID";
    next.sensorCatalogs[0].fields.modeId = "MODE_ID";
    next.satelliteModes = "https://gis.example.co.jp/arcgis/rest/services/MIKAGE/FeatureServer/64";
    setState(next, "config.json");
    openPublish("衛星とモードの紐付けを追加");
  }`);
  await page.getByRole('button', { name: '点検', exact: true }).last().click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot });
  await browser.close();
})();
"""


def test_cfg_01_publish(tmp_path, out):
    (tmp_path / "publish.cjs").write_text(PUBLISH, encoding="utf-8")
    (tmp_path / "answers.json").write_text(json.dumps(ANSWERS), encoding="utf-8")
    shot = tmp_path / "publish.png"
    subprocess.run(["node", str(tmp_path / "publish.cjs"), str(ROOT / "tools" / "config_builder.html"), str(tmp_path / "answers.json"), str(shot)], check=True)
    save(QImage(str(shot)), out, "cfg-01-publish")


# ---- 画像カタログ

def test_catalog_icons(out):
    """The icons at the footprints' middles, each with what it says."""
    from mikage.core.catalog.api import IMAGE_SIGN, OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN
    from mikage.ui.catalog_icons import _draw_count, draw_icon

    img = QImage(1400, 200, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(2, 2)
    font = QFont(APP.font().family())
    font.setPixelSize(15)
    for x, sign, count, chosen, text in (
            (62, OPTICAL_SIGN, 0, False, "光学"), (156, RADAR_SIGN, 0, False, "SAR"), (244, THERMAL_SIGN, 0, False, "IR"),
            (369, IMAGE_SIGN, 0, False, "種別が不明・\n種別の異なる画像"), (519, OPTICAL_SIGN, 3, False, "重なった 3 件"), (637, RADAR_SIGN, 0, True, "選択中")):
        p.save()
        p.translate(x, 30)
        p.scale(1.3, 1.3)
        draw_icon(p, sign, chosen)
        if count:
            _draw_count(p, QPointF(0, 0), count, 1.0)
        p.restore()
        p.setFont(font)
        p.setPen(QColor("#1f2937"))
        p.drawText(QRectF(x - 80, 56, 160, 44), int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), text)
    p.end()
    save(img, out, "catalog-icons", 700)
