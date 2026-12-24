"""
機密区分の表示 in QGIS (ui/level_marks.py, ui/marked_print.py): the band on the
map and the status bar's mark as the settings file is read again, the files,
copies and the report marked, the audit log's level, a print layout's text.
"""
import json
import os

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsExpression, QgsProject, QgsRasterLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage, QTextDocument  # noqa: E402
from qgis.PyQt.QtWidgets import QFileDialog, QWidget  # noqa: E402

from mikage.core import audit, classification  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import expression_functions, settings  # noqa: E402
from mikage.qgis_io.obs_images import CATALOG_URL, IMAGE_ID, LEVEL  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff, plugin  # noqa: E402,F401 (the fixture)
from mikage.ui.level_marks import STATUS_NAME, LevelBand, made_of  # noqa: E402
from mikage.ui.marked_print import print_document  # noqa: E402
from mikage.ui.obs_report_dialog import ReportDialog  # noqa: E402
from mikage.ui.training_mode import TrainingBand  # noqa: E402

PLUGIN_FEATURES = (Observations,)
LEVELS = [{"name": "機密性1"}, {"name": "機密性2", "mark": "【機2】", "color": "#5b21b6", "note": "複製・転送は許可制"},
          {"name": "機密性3", "mark": "【機3】", "color": "#b91c1c", "note": "持出禁止"}]

#: The levels on QGIS's screen too (`qgisBar`: opted in).
BAR = {"levels": LEVELS, "qgisBar": True}


@pytest.fixture
def marked(plugin, tmp_path, monkeypatch):  # noqa: F811 (the fixture)
    """The plugin with a settings file that has a `classification`, and `read(value)` to change it."""
    p, iface, dock, _layers, _ = plugin
    path = tmp_path / "config.json"

    def read(value) -> None:
        path.write_text(json.dumps({"classification": value} if value is not None else {}, ensure_ascii=False), encoding="utf-8")
        p.context.reload()
        APP.processEvents()

    settings.set_config_source(str(path))
    read({**BAR, "default": "機密性2"})
    records = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: records.append((a, k)))
    yield p, iface, dock, read, records
    classification.use(None)


def band_of(iface):
    return next((w for w in iface.canvas.children() if isinstance(w, LevelBand) and not w.removed), None)


def mark_of(iface):
    return iface.window.statusBar().findChild(QWidget, STATUS_NAME)


def test_the_band_and_the_status_bar_follow_the_settings_file(marked):
    p, iface, _dock, read, _ = marked
    band = band_of(iface)
    assert band.level.line == "機密性2（複製・転送は許可制）" and mark_of(iface).text() == "機密性2"
    assert band.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents), "a click on it is the map's"
    assert (band.x(), band.y(), band.width()) == (0, 0, iface.canvas.width())
    assert band.grab().toImage().pixelColor(2, 2) == QColor("#5b21b6")
    # A table of a higher level: the screen may show it.
    read({**BAR, "default": "機密性2", "tables": {"TBL_BUILDING": "機密性3"}})
    assert band_of(iface) is band and band.level.name == "機密性3" and mark_of(iface).text() == "機密性3"
    # The lowest has no mark: shown nowhere, as without the setting.
    read({**BAR, "default": "機密性1"})
    assert band_of(iface) is None
    read({**BAR, "default": "機密性3"})
    assert band_of(iface).level.name == "機密性3"
    # Opted in only: without `qgisBar` nothing on QGIS's screen, while what is handed on keeps its mark.
    read({"levels": LEVELS, "default": "機密性3"})
    assert band_of(iface) is None and classification.of("observations-csv").name == "機密性3"
    assert wait_for(lambda: mark_of(iface) is None, 3000)
    read({**BAR, "default": "機密性3"})
    assert band_of(iface).level.name == "機密性3" and mark_of(iface).text() == "機密性3"
    read(None)
    assert band_of(iface) is None and classification.current().screen() is None


def test_the_practice_band_is_below_it_and_goes_up_without_it(marked):
    _p, iface, _dock, read, _ = marked
    practice = TrainingBand(iface.canvas, [("終了", lambda: None)], "練習用のデータ", iface.bar)
    band = band_of(iface)
    assert band.y() == 0 and practice.y() == band.height()
    read(None)
    assert practice.y() == 0
    practice.remove()


def test_what_is_saved_and_copied_has_the_level(marked, tmp_path, monkeypatch):
    _p, _iface, dock, read, records = marked
    offered = []

    def save(_parent, _title, name, *_a):
        offered.append(os.path.basename(name))
        return str(tmp_path / os.path.basename(name)), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(save))
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶")
    dock.submit()
    path = dock.save_csv()
    assert offered[-1].startswith("【機2】") and os.path.exists(path)
    head, line = open(path, encoding="utf-8-sig").read().splitlines()
    assert head.endswith(",機密区分") and line.endswith(",機密性2") and "【機2】" not in head + line, "a column, no mark in its contents"
    (args, more) = next(r for r in records if r[0][:2] == ("export", "observations-csv"))
    assert args[2] == path and more["detail"] == {"level": "機密性2"}
    # The report: its page and its PDF.
    dialog = ReportDialog(dock, dock.book, dock.canvas, dock)
    dialog.map_check.setChecked(False)
    made = []
    dialog.make(lambda html, o, image: made.append((html, o, image)))
    assert wait_for(lambda: made, 10000)
    dialog._save_html(*made[0])
    assert offered[-1].startswith("【機2】") and "<b style=\"background:#5b21b6" in (tmp_path / offered[-1]).read_text(encoding="utf-8")
    dialog._pdf(*made[0])
    assert offered[-1].startswith("【機2】") and offered[-1].endswith(".pdf") and (tmp_path / offered[-1]).stat().st_size > 1000
    reports = [k["detail"] for a, k in records if a[1] == "observation-report"]
    assert reports == [{"level": "機密性2"}] * 2
    assert "機密性2" in dock.api().observation_report(title="週報", map=False)["html"]
    # Without the setting: as before.
    read(None)
    dock.save_csv()
    assert not offered[-1].startswith("【") and records[-1][1]["detail"] is None


class Paper(QImage):
    """A printer whose pages are pictures (what print_document asks of a QPrinter)."""

    def __init__(self):
        super().__init__(2480, 3508, QImage.Format.Format_RGB32)
        for dots in (self.setDotsPerMeterX, self.setDotsPerMeterY):
            dots(11811)  # A4 at 300 dpi, finer than the screen as a printer is
        self.fill(QColor("white"))
        self.pages = []

    def newPage(self) -> None:  # noqa: N802 (Qt's name)
        here = self.bits()  # (as it is: painted on, it can't be filled or copied by Qt)
        here.setsize(self.sizeInBytes())
        self.pages.append(QImage(bytes(here), self.width(), self.height(), self.bytesPerLine(), self.format()).copy())
        here[:] = b"\xff" * self.sizeInBytes()


def test_every_printed_page_has_the_level_on_top():
    level = classification.Marking(classification.Level("機密性3", "【機3】", "#b91c1c", "持出禁止", 2))
    doc = QTextDocument()
    doc.setHtml("".join(f"<p>記録 {i}</p>" for i in range(120)))
    paper = Paper()
    count = print_document(doc, paper, level)
    pages = [*paper.pages, paper]
    assert count == len(pages) == 5, "as many as without the level"

    def colours(page, left, top, right, bottom) -> set:
        """In cm from the page's corner."""
        return {page.pixelColor(x, y).name() for x in range(int(left * 118), int(right * 118), 3) for y in range(int(top * 118), int(bottom * 118), 3)}

    for page in pages:
        assert "#b91c1c" in colours(page, 5, 0, 16, 2)
        assert colours(page, 0, 0, 2, 29) == {"#ffffff"}, "the margin"
        text = colours(page, 2, 2, 5, 3.5)
        assert "#b91c1c" not in text and len(text) > 1, "the text begins 2 cm from the corner"


def test_a_print_layout_may_say_the_level(marked):
    _p, _iface, _dock, read, _ = marked
    expression_functions.register()
    text = "[% mikage_classification() %] [% mikage_classification_note() %]"
    assert QgsExpression.replaceExpressionText(text, None) == "機密性2 複製・転送は許可制"
    read(None)
    assert QgsExpression.replaceExpressionText(text, None).strip() == ""
    expression_functions.unregister()


# ---------------------------------------------------------------- 1 件ごとの機密区分 (SECURITY_LEVEL)

def from_catalog(layer, level="", id=""):
    """The layer as one opened from a catalog that says its level (catalog_io.remember)."""
    layer.setCustomProperty(CATALOG_URL, "https://example.com/arcgis/rest/services/Catalog/FeatureServer/0")
    layer.setCustomProperty(IMAGE_ID, id or layer.name())
    if level:
        layer.setCustomProperty(LEVEL, level)


def test_the_band_goes_up_while_an_image_above_it_is_open(marked, tmp_path):
    _p, iface, _dock, _read, _ = marked
    project = QgsProject.instance()
    assert band_of(iface).level.name == "機密性2"
    low, high = (QgsRasterLayer(geotiff(tmp_path / f"{n}.tif", "2026-10-05T01:00:00Z"), n) for n in ("low", "high"))
    from_catalog(low, "機密性1")
    from_catalog(high, "機密性3")
    project.addMapLayer(low)
    APP.processEvents()
    assert band_of(iface).level.name == "機密性2", "one below the tables' leaves it"
    project.addMapLayer(high)
    assert wait_for(lambda: band_of(iface).level.name == "機密性3" and mark_of(iface).text() == "機密性3", 3000)
    project.removeMapLayer(high.id())
    assert wait_for(lambda: band_of(iface).level.name == "機密性2", 3000)


def test_a_record_takes_its_images_level_and_may_be_raised(marked):
    _p, iface, dock, read, _ = marked
    first, second = dock.book.images[0], dock.book.images[1]
    project = QgsProject.instance()
    from_catalog(project.mapLayer(first.layer_id), "機密性1")
    from_catalog(project.mapLayer(second.layer_id), "機密性3")
    dock.refresh_images()
    assert [e.level for e in dock.book.images] == ["機密性1", "機密性3", ""]
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    box = dock.level_select
    assert not box.isHidden() and not dock.level_label.isHidden() and box.parentWidget() is dock.detail_page
    assert dock.form_tabs.currentWidget() is dock.basic_page
    details = lambda: dock.form_tabs.tabText(dock.form_tabs.indexOf(dock.detail_page))  # noqa: E731
    assert details() == "詳細", "the image's own is put by itself: not counted"
    assert [box.itemText(i) for i in range(box.count())] == ["機密性2", "機密性3"] and box.currentText() == "機密性2", "not below the table's"
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶")
    dock.submit()
    record = dock.book.records[0]
    assert record.level == "機密性2" and band_of(iface).level.name == "機密性3", "an image of the list is above it"
    # Raised by hand; opened again, as it is; a change of something else keeps it.
    dock.open_record(record)
    box.setCurrentIndex(box.findData("機密性3"))
    assert details() == "詳細 1", "raised by hand"
    dock.submit()
    assert dock.book.records[0].level == "機密性3"
    # The next image's: only its own.
    dock.step(1)
    dock.map_clicked(139.65, 35.55, None)
    assert [box.itemText(i) for i in range(box.count())] == ["機密性3"]
    dock.object_input.setText("B")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert [o.level for o in dock.book.records if o.object_name == "B"] == ["機密性3"]
    # The dock closed: its records are not on the screen; those images are.
    project.removeMapLayer(second.layer_id)
    APP.processEvents()
    assert classification.held("画像").name == "機密性1" and band_of(iface).level.name == "機密性3"
    dock.hide()
    assert band_of(iface).level.name == "機密性2"
    dock.show()
    assert band_of(iface).level.name == "機密性3"
    # Without the setting: no such row, what is kept stays.
    read(None)
    dock.set_active(True)
    dock.map_clicked(139.72, 35.62, None)
    assert box.isHidden() and dock.level_label.isHidden()
    dock.object_input.setText("C")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert {o.object_name: o.level for o in dock.book.records} == {"A": "機密性3", "B": "機密性3", "C": "機密性1"}


def test_the_form_has_the_names_and_the_record_the_code(marked):
    """tsudo 2026-12-24 「区分の登録、符号だけにして、表示のとき読み替え」."""
    _p, _iface, dock, read, _ = marked
    read({"levels": [{**v, "code": f"C{i}"} for i, v in enumerate(LEVELS, 1)], "default": "C2"})
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    box = dock.level_select
    assert [(box.itemText(i), box.itemData(i)) for i in range(box.count())] == [("機密性2", "C2"), ("機密性3", "C3")]
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert dock.book.records[0].level == "C2"
    dock.table.selectAll()
    dialog = dock.bulk_edit()
    dialog.tick("level", "機密性3")
    dialog._ok()
    assert dock.book.records[0].level == "C3"
    dock.open_record(dock.book.records[0])
    assert box.currentText() == "機密性3"


def test_records_chosen_together_are_raised(marked):
    _p, _iface, dock, read, _ = marked
    for name, lon in (("A", 139.65), ("B", 139.7)):
        dock.book.add(lon, 35.6, object=name, kind="船舶", activity="停泊")
    dock.render()
    dock.table.selectAll()
    dialog = dock.bulk_edit()
    dialog.tick("level", "機密性3")
    dialog._ok()
    assert {o.level for o in dock.book.records} == {"機密性3"}
    read(None)
    dock.table.selectAll()
    assert "level" not in dock.bulk_edit().ticks


#: 情報の種類 (tsudo 2026-12-24): the levels, and under them any number of these.
KINDS = {**BAR, "categories": [{"code": "B", "name": "営業情報"}, {"code": "T", "name": "技術情報"}, "特許"], "default": "機密性2",
         "tables": {"TBL_IMAGING_REQUEST": {"level": "機密性2", "categories": ["営業情報"]}}}


def test_the_screen_says_every_kind_of_information_and_what_it_is_made_of(marked, tmp_path):
    """「秘密の営業情報と、秘密の技術情報があったら、画面としては秘密、営業情報、技術情報」."""
    _p, iface, _dock, read, _ = marked
    read(KINDS)
    plain = band_of(iface).grab().toImage()
    assert mark_of(iface).text() == "機密性2・営業情報"
    image = QgsRasterLayer(geotiff(tmp_path / "image.tif", "2026-10-05T01:00:00Z"), "image")
    from_catalog(image, "機密性3//T")
    QgsProject.instance().addMapLayer(image)
    assert wait_for(lambda: mark_of(iface).text() == "機密性3・営業情報・技術情報", 3000), mark_of(iface).text()
    band = band_of(iface)
    assert band.accessibleName() == "機密性3・営業情報・技術情報（持出禁止）" and band.grab().toImage() != plain
    assert made_of(band.level).splitlines() == [
        "機密区分: 機密性3・営業情報・技術情報（持出禁止）", "内訳:", "　開いている観測記録: 機密性3・技術情報", "　開いている画像: 機密性3・技術情報",
        "　撮像依頼台帳: 機密性2・営業情報", "　ほかの表: 機密性2"]


def test_a_records_kinds_are_its_images_and_those_ticked(marked):
    _p, _iface, dock, read, _ = marked
    read(KINDS)
    first = dock.book.images[0]
    from_catalog(QgsProject.instance().mapLayer(first.layer_id), "機密性2//T")
    dock.refresh_images()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    boxes = lambda: {b.text(): (b.isChecked(), b.isEnabled()) for b in dock.level_fields.boxes.values()}  # noqa: E731
    details = lambda: dock.form_tabs.tabText(dock.form_tabs.indexOf(dock.detail_page))  # noqa: E731
    assert not dock.category_label.isHidden() and details() == "詳細"
    assert boxes() == {"営業情報": (False, True), "技術情報": (True, False), "特許": (False, True)}, "its image's: ticked, not to be taken away"
    dock.level_fields.boxes["特許"].setChecked(True)
    assert details() == "詳細 1"
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert dock.book.records[0].level == "機密性2//T,特許"
    dock.open_record(dock.book.records[0])
    assert boxes()["特許"] == (True, True)
    dock.level_fields.boxes["特許"].setChecked(False)
    dock.submit()
    assert dock.book.records[0].level == "機密性2//T"
    dock.table.selectAll()
    dialog = dock.bulk_edit()
    dialog.tick("category", "営業情報")
    dialog._ok()
    assert dock.book.records[0].level == "機密性2//B,T", "added to what it has"
    # Without kinds in the settings: no such row.
    from_catalog(QgsProject.instance().mapLayer(first.layer_id), "機密性2")
    dock.refresh_images()
    read({**BAR, "default": "機密性2"})
    dock.set_active(True)
    dock.map_clicked(139.72, 35.62, None)
    assert dock.category_label.isHidden() and dock.level_fields.checks.isHidden() and not dock.level_select.isHidden()
