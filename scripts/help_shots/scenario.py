"""
The screenshots of the help's 「画面つきの手順書」, taken in a real QGIS
against scripts/mock_esri (started by make_shots.py, which runs this with
`qgis --code`). Environment: SHOTS (folder for the pictures), FLOWS (which
flows, comma-separated: obs, request, plan, check, layer, areas, screen, trial, level; default all), WORK (a folder
for files written on the way).
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import QDate, QPoint, QRect, Qt, QVariant
from qgis.PyQt.QtGui import QColor, QImage, QPainter
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QMessageBox,
    QScrollArea,
    QToolBar,
    QWidget,
)
from qgis.utils import iface, plugins
from shots_lib import (
    Runner,
    fit_left,
    fit_right,
    global_rect,
    later,
    map_rect,
    save_button,
    moved,
    settle,
    shoot,
    shoot_screen,
    side_by_side,
    table_rows,
    without_blank_end,
)

OUT = os.environ["SHOTS"]
WORK = os.environ.get("WORK", OUT)
FLOWS = [f for f in os.environ.get("FLOWS", "obs,request,plan,check,layer,areas,screen,trial,level").split(",") if f]
LOG = open(os.path.join(OUT, "scenario.log"), "w", encoding="utf-8")
#: The width of the pictures of the whole window, as shown in the help.
WIDE = 720
#: The 観測記録 dock wide enough for its rows.
OBS_WIDTH = 660
#: The part of the map shown beside the 観測記録 dock.
OBS_MAP = 300
#: The part of the map shown beside the docks of the imaging plan.
PLAN_MAP = 260
#: The main window for each flow (the plan's docks shorter: less empty list below their rows).
WINDOW = {"obs": (1600, 1000), "request": (1600, 640), "plan": (1600, 800), "check": (1600, 820), "layer": (1600, 640),
          "areas": (1600, 1050), "screen": (1400, 1050), "trial": (1600, 1000), "level": (1400, 820)}
#: The name of the background map added for the pictures.
BASEMAP_NAME = "背景（見本）"


def log(text: str) -> None:
    print(text, file=LOG, flush=True)


win = iface.mainWindow()
canvas = iface.mapCanvas()


def path(name: str) -> str:
    return os.path.join(OUT, name + ".png")


def plugin():
    return plugins["mikage"]


def dock(name: str) -> QDockWidget:
    return plugin().docks[name]


def layout(left=(), right=(), widths=(440, 440), bottom=()):
    """Only these docks shown: the left ones tabbed on the left, the right ones on the right."""
    for d in win.findChildren(QDockWidget):
        if d.isVisible():
            d.hide()
    for area, docks in ((Qt.DockWidgetArea.LeftDockWidgetArea, left), (Qt.DockWidgetArea.RightDockWidgetArea, right),
                        (Qt.DockWidgetArea.BottomDockWidgetArea, bottom)):
        first = None
        for d in docks:
            d.setFloating(False)
            win.addDockWidget(area, d)
            if first is not None:
                win.tabifyDockWidget(first, d)
            first = first or d
            d.show()
    shown = [d for d in (list(left[:1]) + list(right[:1])) if d]
    if shown:
        win.resizeDocks(list(shown), list(widths[:len(shown)]), Qt.Orientation.Horizontal)
    settle(10)


def toolbar_button(text: str):
    """The plugin toolbar's button with that text (its action's)."""
    for bar in win.findChildren(QToolBar):
        for action in bar.actions():
            if action.text().rstrip("…") == text.rstrip("…") and bar.widgetForAction(action) is not None and bar.isVisible():
                return bar.widgetForAction(action)
    return None


def quiet_bar():
    """The message bar emptied (notices of the steps before)."""
    iface.messageBar().clearWidgets()


def modal():
    return QApplication.activeModalWidget()


# --- 1. 画像検索 → 観測記録の保存 → 担当完了 ----------------------------------------------------------


def sample_images() -> list:
    """The mock's sample images (id, time, ships) as it made them."""
    with open(os.path.join(WORK, "mock", "files", "catalog", "images.json"), encoding="utf-8") as f:
        return json.load(f)


def window_part(left: int, right: int, top: int = 0, bottom: int = 0) -> QRect:
    """A part of the main window: columns left..right (negative: from the right edge), rows top..bottom (0: to the bottom)."""
    w, h = win.width(), win.height()
    right = w + right if right <= 0 else right
    bottom = h + bottom if bottom <= 0 else bottom
    return QRect(left, top, right - left, bottom - top)


def dock_and_map(d: QDockWidget, map_px: int = 360, top: int | None = None, bottom: int | None = None) -> QRect:
    """The dock and the map beside it (from `top`: the dock's top; down to `bottom` or the dock's end), in the main window's pixels."""
    rect = QRect(d.mapTo(win, d.rect().topLeft()), d.size())
    top = rect.top() - 4 if top is None else top
    end = rect.bottom() if bottom is None else min(rect.bottom(), bottom)
    return QRect(max(0, rect.left() - map_px), top, rect.width() + map_px, end - top + 1)


def below_rows(table, extra: int = 60) -> int:
    """The window's row a little under a table's last row (a picture cut there, without the empty list)."""
    return table_rows(table, win).bottom() + extra


def hide_columns(table, columns, names) -> None:
    """Columns left out of a picture (so that those after them fit in the dock's width)."""
    for name in names:
        table.setColumnHidden(list(columns).index(name), True)
    table.resizeColumnsToContents()


#: Shown in the pictures instead of the folder the files are really written to (a temporary one).
SHOWN_FOLDER = "D:/撮像計画ファイル"


def table_row(table, row: int, owner: QWidget) -> QRect:
    """A whole row of a table view, in the owner's pixels."""
    view = table.viewport()
    first = table.visualRect(table.model().index(row, 0))
    rect = QRect(0, first.top(), view.width(), first.height())
    return moved(rect, view, owner)


def union(*rects: QRect) -> QRect:
    out = None
    for r in rects:
        out = QRect(r) if out is None else out.united(r)
    return out


def rect_in(widget: QWidget, owner: QWidget) -> QRect:
    """A widget's rectangle in the owner's pixels."""
    return moved(widget.rect(), widget, owner)


def dock_title(d: QDockWidget, owner: QWidget) -> QRect:
    """A dock's title bar (its name), in the owner's pixels."""
    r = rect_in(d, owner)
    return QRect(r.left(), r.top(), r.width(), 22)


def toolbar_picture(name: str, buttons: list) -> None:
    """The plugin's toolbar with the flow's buttons numbered under them."""
    bar = buttons[0].parentWidget()
    shown = [bar.widgetForAction(a) for a in bar.actions() if bar.widgetForAction(a) is not None and bar.widgetForAction(a).isVisible()]
    r = union(*[rect_in(w, win) for w in shown])
    shoot(path(name), win, marks=[(b, str(i + 1), "bottom") for i, b in enumerate(buttons)],
          crop=QRect(r.left() - 6, r.top() - 4, r.width() + 12, r.height() + 34))


def with_label(widget: QWidget, owner: QWidget, text: str = "") -> QRect:
    """A field and its caption on its left (the nearest label on the same line), in the owner's pixels: the numbered badge then stands left of the caption."""
    from qgis.PyQt.QtWidgets import QLabel

    field = rect_in(widget, owner)
    best = None
    for label in owner.findChildren(QLabel):
        if not label.isVisible() or not label.text() or (text and not label.text().startswith(text)):
            continue
        r = rect_in(label, owner)
        if r.right() <= field.left() + 2 and r.top() < field.bottom() and r.bottom() > field.top():
            if best is None or r.right() > best.right():
                best = r
    return field if best is None else field.united(best)


def grid_row(grid, row: int, owner: QWidget) -> QRect:
    """A row of a grid layout (its caption and its widgets), in the owner's pixels."""
    rects = []
    for c in range(grid.columnCount()):
        item = grid.itemAtPosition(row, c)
        if item is not None and item.widget() is not None and item.widget().isVisible():
            rects.append(rect_in(item.widget(), owner))
    return union(*rects)


def draw_polygon(catalog, corners) -> None:
    """The polygon of 「範囲を描く」 as it looks while drawn: the corners clicked and the line to the mouse."""
    tool = catalog.draw_tool
    tool.points = [QgsPointXY(x, y) for x, y in corners[:-1]]
    tool._show(QgsPointXY(*corners[-1]))


#: The area drawn in the picture of 「範囲を描く」 (longitude, latitude; the last one where the mouse is).
DRAWN = [(139.712, 35.262), (139.792, 35.268), (139.788, 35.336), (139.735, 35.338)]


def flow_obs():
    catalog = dock("SatObsImageCatalog")
    obs = dock("SatObsObservations")
    cat_button, obs_button = toolbar_button("画像カタログ"), toolbar_button("観測記録")
    save_button(path("btn-catalog"), cat_button)
    save_button(path("btn-obs"), obs_button)
    layout()
    canvas.setExtent(QgsRectangle(139.70, 35.25, 139.80, 35.35))
    canvas.refresh()
    yield 800
    quiet_bar()
    toolbar_picture("obs-00-toolbar", [cat_button, obs_button])
    # 1-1 画像カタログのドック.
    layout(left=[catalog], widths=(430,))
    yield 1200
    quiet_bar()
    top = rect_in(catalog, win)
    shoot(path("obs-01-dock"), win, marks=[(cat_button, "1", "bottom"), (dock_title(catalog, win), "2", "right")],
          crop=window_part(0, 760, 0, top.top() + 330))
    # 1-2 範囲: the list open.
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("extent"))
    catalog.area_box.showPopup()
    yield 600
    popup = catalog.area_box.view().window()
    form_top = global_rect(catalog.catalog_box).top() - 8
    bottom = max(global_rect(popup).bottom(), global_rect(catalog.keyword).bottom()) + 8
    whole = global_rect(catalog)
    shoot_screen(path("obs-02-area"), QRect(whole.left(), form_top, whole.width(), bottom - form_top),
                 marks=[(catalog.area_box, "1"), (global_rect(popup), "")])
    catalog.area_box.hidePopup()
    yield 300
    # 範囲を描く: the polygon while it is drawn.
    catalog.draw_button.setChecked(True)
    yield 300
    fit_left(canvas, 139.70, 35.25, 139.80, 35.35, strip=440, border=20)
    yield 800
    draw_polygon(catalog, DRAWN)
    yield 800
    left = rect_in(catalog, win)
    shoot(path("obs-03-draw"), win, marks=[(catalog.draw_button, "1"), (map_rect(canvas, 139.712, 35.262, 139.792, 35.338).translated(canvas.mapTo(win, canvas.rect().topLeft())).adjusted(-8, -8, 8, 8), "2", "top")],
          crop=window_part(0, left.right() + 440, left.top(), left.bottom()), width=WIDE)
    catalog.draw_tool.points = []
    catalog.draw_tool._show()
    catalog.draw_button.setChecked(False)
    catalog.set_drawn(None)
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("extent"))
    canvas.setExtent(QgsRectangle(139.70, 35.25, 139.80, 35.35))
    canvas.refresh()
    yield 800
    # 1-3 撮像日時.
    today = QDate.currentDate()
    catalog.acquired_from.setText(today.addDays(-7).toString("yyyy-MM-dd"))
    catalog.acquired_to.setText(today.toString("yyyy-MM-dd"))
    yield 300
    a = rect_in(catalog.area_box, catalog)
    k = rect_in(catalog.keyword, catalog)
    shoot(path("obs-04-date"), catalog, marks=[(catalog.acquired_from, "1"), (catalog.acquired_to, "2", "top")],
          crop=QRect(0, a.top() - 6, catalog.width(), k.bottom() - a.top() + 12))
    # 1-4 検索.
    catalog.search()
    yield lambda: catalog.search_button.isEnabled() and catalog.model.rowCount() > 0
    catalog.table.resizeColumnsToContents()
    yield 500
    quiet_bar()
    shoot(path("obs-05-search"), catalog, marks=[(catalog.search_button, "1"), (catalog.status, "2", "top"), (table_rows(catalog.table, catalog), "3")],
          crop=[catalog.search_button, table_rows(catalog.table, catalog)], margin=6)
    # 2-1 選ぶ: the row and its footprint on the map.
    newest = max(catalog.model.records, key=lambda r: r.attributes["ACQ_TIME"])
    row = catalog.model.records.index(newest)
    from mikage.qgis_io.catalog_io import footprint
    shape = footprint(newest.geometry)
    ext = shape.boundingBox() if shape is not None else QgsRectangle(139.72, 35.27, 139.78, 35.33)
    fit_left(canvas, ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum(), strip=440, border=40)
    catalog.table.selectRow(row)
    yield 1500
    quiet_bar()
    on_map = map_rect(canvas, ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum()).translated(canvas.mapTo(win, canvas.rect().topLeft()))
    shoot(path("obs-06-select"), win, marks=[(table_row(catalog.table, row, win), "1"), (on_map.adjusted(-6, -6, 6, 6), "2", "top")],
          crop=window_part(0, left.right() + 440, left.top(), left.bottom()), width=WIDE)
    # 2-2 開く.
    # The options one to a row under the buttons, in 「開き方と表示」 opened (2026-11-28); closed again after.
    catalog.options_fold.set_open(True)
    yield 400
    options = rect_in(catalog.options_fold, catalog)
    shoot(path("obs-07-open"), catalog, marks=[(catalog.buttons["open"], "1"), (options.adjusted(-3, -3, 3, 3), "2")],
          crop=[catalog.buttons["open"], options], margin=6)
    catalog.options_fold.set_open(False)
    catalog.open_records([newest])
    yield lambda: any(isinstance(l, QgsRasterLayer) for l in QgsProject.instance().mapLayers().values())
    yield 2500
    fit_left(canvas, ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum(), strip=440, border=40)
    yield 2000
    quiet_bar()
    shoot(path("obs-08-opened"), win, crop=window_part(0, left.right() + 440, left.top(), left.bottom()), width=WIDE)
    image_id = newest.id
    log(f"opened {image_id}")
    # 3 観測記録ドック: the store, the image, the 分担 line. The map wider, the catalog's work done.
    layout(right=[obs], widths=(OBS_WIDTH,))
    if obs.store_select.findText("モック観測記録") >= 0:
        obs.store_select.setCurrentIndex(obs.store_select.findText("モック観測記録"))
    yield lambda: obs.book is not None and obs.book.loaded and obs.book.current is not None
    # 分担 read: everyone's, or only this image's rows (since 2026-11-19).
    yield lambda: obs.assignment_bar.read_at > 0 or bool(obs.assignment_bar._image_read_at)
    ships = next(p for p in sample_images() if p["id"] == image_id)["ships"]
    lons, lats = [s["lon"] for s in ships], [s["lat"] for s in ships]
    ship_area = (min(lons) - 0.004, min(lats) - 0.004, max(lons) + 0.004, max(lats) + 0.004)
    fit_right(canvas, *ship_area, strip=OBS_MAP, border=70)
    yield 1500
    quiet_bar()
    shoot(path("obs-09-dock"), win, marks=[(obs.store_select, "1"), (obs.images_part.image_select, "2"), (obs.assignment_bar, "3")],
          crop=dock_and_map(obs, OBS_MAP, bottom=below_rows(obs.table_part.table, 180)), width=WIDE)
    # 4 クリック記録: the image is taken (分担) first.
    obs.modes_part.record_button.setChecked(True)
    yield lambda: obs.active
    yield lambda: obs.assignment_bar.read_at > 0 and obs.assignment_bar.check_button.isVisible()
    yield 500
    quiet_bar()
    shoot(path("obs-10-record"), obs, marks=[(obs.modes_part.record_button, "1"), (obs.assignment_bar.label, "2")],
          crop=[obs.store_select, obs.modes_part.record_button, obs.status], margin=6)
    # 7-3 (shot now, while the marks of the image before are all there): すべて継続・すべて消失.
    shoot(path("obs-16-all"), obs, marks=[(obs.view_part.carry_label, "1"), (obs.view_part.carry_all_button, "2", "top"), (obs.view_part.absent_all_button, "3", "top")],
          crop=[obs.modes_part.record_button, obs.view_part.carry_label, obs.view_part.absent_all_button], margin=(6, 30))
    # 5 Close to the ship to record.
    new = next(s for s in ships if s["n"] == 2)
    d = 0.007
    canvas.setExtent(QgsRectangle(new["lon"] - d * 1.4, new["lat"] - d, new["lon"] + d * 1.4, new["lat"] + d))
    canvas.refresh()
    yield 1500
    k = 0.0011
    near = map_rect(canvas, new["lon"] - k, new["lat"] - k, new["lon"] + k, new["lat"] + k)
    shoot(path("obs-11-click"), canvas, marks=[(near, "1")], crop=near.adjusted(-260, -150, 260, 150), pad=0)
    obs.map_input_part.map_clicked(new["lon"], new["lat"], None)
    yield lambda: obs.form_part.form.isVisible()
    yield 500
    # 6-1 種別: 大分類 → 種別 → 級.
    obs.form_part.choose_kind(["船舶", "貨物船"])
    yield 500
    grid, levels = obs.form_part.kind_levels.grid, obs.form_part.kind_levels
    marks = [(grid_row(grid, levels.row_at[r], obs.form_part.form), str(r + 1)) for r in range(min(3, levels.rows))] if grid is not None else []
    shoot(path("obs-12-kind"), obs.form_part.form, marks=marks + [(obs.form_part.kind_input, "")],
          crop=[obs.form_part.object_label, obs.form_part.object_input, obs.form_part.kind_section], margin=(8, 6))
    # 6-2 活動・確度.
    obs.form_part.pick_activity("停泊")
    obs.form_part.confidence_select.setCurrentIndex(max(0, obs.form_part.confidence_select.findData("推定")))
    yield 500
    shoot(path("obs-13-activity"), obs.form_part.form, marks=[(obs.form_part.chips_box, "1"), (obs.form_part.activity_input, "2", "right"), (obs.form_part.confidence_select, "3")],
          crop=[obs.form_part.activity_section, obs.form_part.confidence_select], margin=(8, 6))
    # 6-3 備考・記録.
    obs.form_part.note_input.setText("岸壁の沖で停泊")
    yield 500
    shoot(path("obs-14-submit"), obs.form_part.form, marks=[(obs.form_part.note_input, "1"), (obs.form_part.submit_button, "2")],
          crop=[obs.form_part.note_input, obs.form_part.submit_button], margin=(8, 8))
    obs.form_part.submit()
    yield lambda: not obs.form_part.form.isVisible()
    yield 1000
    # こうなれば OK: on the map and in the list.
    fit_right(canvas, *ship_area, strip=OBS_MAP, border=70)
    yield 1800
    quiet_bar()
    mine = obs.table_part.table.model().rowCount()
    kept = None
    for r in range(mine):
        if "岸壁の沖" in " ".join(str(obs.table_part.table.model().index(r, c).data() or "") for c in range(obs.table_part.table.model().columnCount())):
            kept = r
    k2 = 0.0016
    spot = map_rect(canvas, new["lon"] - k2, new["lat"] - k2, new["lon"] + k2, new["lat"] + k2).translated(canvas.mapTo(win, canvas.rect().topLeft()))
    shoot(path("obs-15-recorded"), win, marks=[(spot, "1")] + ([(table_row(obs.table_part.table, kept, win), "2")] if kept is not None else []),
          crop=dock_and_map(obs, OBS_MAP, bottom=below_rows(obs.table_part.table, 180)), width=WIDE)
    # 7 前の画像にいた対象物 (白抜きの印): click it, 継続.
    ghost = next((m for m in obs.overlay_part.scene().marks if m.role == "ghost"), None)
    if ghost is not None:
        canvas.setExtent(QgsRectangle(ghost.lon - d * 1.4, ghost.lat - d, ghost.lon + d * 1.4, ghost.lat + d))
        canvas.refresh()
        yield 1500
        near = map_rect(canvas, ghost.lon - k, ghost.lat - k, ghost.lon + k, ghost.lat + k)
        shoot(path("obs-17-ghost"), canvas, marks=[(near, "1")], crop=near.adjusted(-260, -150, 260, 150), pad=0)
        obs.map_input_part.map_clicked(ghost.lon, ghost.lat, ghost)
        yield lambda: obs.form_part.form.isVisible()
        obs.form_part.pick_activity("停泊")
        yield 500
        shoot(path("obs-18-carry"), obs.form_part.form, marks=[(obs.form_part.submit_button, "1"), (obs.form_part.absent_button, "2", "top")],
              crop=[obs.form_part.note_input, obs.form_part.submit_button, obs.form_part.absent_button], margin=(8, 30))
        # 対象物ごと削除 (tsudo 2026-12-16): the form's 「その他 ▾」 opened on it (nothing deleted; closed again).
        # Opened up and to the left of the button, over the form (below it is QGIS's status bar), room for ① above the button.
        more = obs.form_part.form_more_menu
        size, button = more.sizeHint(), obs.form_part.form_more_button
        more.popup(button.mapToGlobal(QPoint(-size.width() - 8, -size.height() - 6)))
        yield 700
        more.setActiveAction(obs.form_part.remove_thing_button)
        yield 400
        r = more.actionGeometry(obs.form_part.remove_thing_button)
        form, menu = global_rect(obs.form_part.form), global_rect(more)
        top = min(global_rect(obs.form_part.note_input).top(), menu.top()) - 10
        bottom = max(global_rect(obs.form_part.submit_button).bottom(), menu.bottom()) + 8
        left, right = min(form.left(), menu.left()) - 4, max(form.right(), menu.right()) + 4
        shoot_screen(path("obs-remove-thing"), QRect(left, top, right - left, bottom - top),
                     marks=[(obs.form_part.form_more_button, "1", "top"), (QRect(more.mapToGlobal(r.topLeft()), r.size()), "2")])
        more.hide()
        yield 300
        # What is asked before it (取消: nothing deleted, the form still open).
        later(obs.thing_removal_part.remove_form_thing)
        yield lambda: isinstance(modal(), QMessageBox)
        yield 500
        box = modal()
        shoot(path("obs-remove-thing-ask"), box)
        box.escapeButton().click()
        yield lambda: modal() is None
        yield 300
        obs.form_part.submit()
        yield lambda: not obs.form_part.form.isVisible()
        yield 1000
    else:
        log("no ghost: obs-17/18 not taken")
    # 8 記録を確かめる: the rows recorded and the one of the image before still to look at (grey).
    fit_right(canvas, *ship_area, strip=OBS_MAP, border=70)
    yield 2000
    quiet_bar()
    model = obs.table_part.table.model()
    grey = [r for r in range(model.rowCount()) if "前の画像" in " ".join(str(model.index(r, c).data() or "") for c in range(model.columnCount()))]
    done = [r for r in range(model.rowCount()) if r not in grey]
    marks = []
    if done:
        marks.append((union(*[table_row(obs.table_part.table, r, win) for r in done]), "1"))
    if grey:
        marks.append((union(*[table_row(obs.table_part.table, r, win) for r in grey]), "2"))
    shoot(path("obs-19-list"), win, marks=marks, crop=dock_and_map(obs, OBS_MAP, bottom=below_rows(obs.table_part.table, 180)), width=WIDE)
    log(f"obs rows: done {done} grey {grey}")
    yield 500
    # 9 点検して完了 (2026-12-07: nothing found, 完了 without a window; something found, its window's このまま完了).
    shoot(path("obs-20-done-before"), obs, marks=[(obs.assignment_bar.check_button, "1")], crop=[obs.assignment_bar], margin=(4, 5))
    obs.assignment_bar.check_button.click()
    yield lambda: obs.ownership_part.check_dialog() is not None or "完了" in obs.assignment_bar.label.text()
    if obs.ownership_part.check_dialog() is not None:
        log("点検: findings, このまま完了")
        obs.ownership_part.check_dialog().accept()
    yield lambda: "完了" in obs.assignment_bar.label.text()
    yield 500
    shoot(path("obs-21-done-after"), obs, marks=[(obs.assignment_bar.label, "")], crop=[obs.assignment_bar], margin=(4, 5))
    # 完了 opens 「画像の評価」 when the image has no rating yet: put away (not part of these steps; it would stay over the docks).
    yield 1500
    review = getattr(obs.review_bar, "dialog", None)
    if review is not None:
        review.close()
    layout(left=[catalog], right=[obs], widths=(430, OBS_WIDTH))
    catalog.search()
    yield lambda: catalog.search_button.isEnabled() and catalog.model.rowCount() > 0
    yield 1500
    catalog.table.resizeColumnsToContents()
    yield 300
    shoot(path("obs-22-catalog-done"), catalog, marks=[(table_row(catalog.table, 0, catalog), "1")],
          crop=[table_rows(catalog.table, catalog)], margin=4)
    # 9-3 次の画像.
    layout(right=[obs], widths=(OBS_WIDTH,))
    yield 800
    shoot(path("obs-23-next"), obs, marks=[(obs.images_part.prev_button, "1", "top"), (obs.images_part.image_select, "2", "top"), (obs.images_part.next_button, "3", "top")],
          crop=[obs.images_part.prev_button, obs.images_part.next_button], margin=(8, 30))
    log("obs labels: " + obs.assignment_bar.label.text())
    # The images opened are not part of the next steps.
    for layer in list(QgsProject.instance().mapLayers().values()):
        if isinstance(layer, QgsRasterLayer) and layer.name() != BASEMAP_NAME:
            QgsProject.instance().removeMapLayer(layer.id())


# --- 2. 撮像依頼 (依頼元) → 3. 計算・書き出し・採否 (計画の担当) → 2. 計画の確認 (依頼元) ----------------------------

#: The requester's request (its name), and its area (west, south, east, north).
MINE = "横須賀沖 岸壁（臨時）"
MINE_AREA = (139.738, 35.302, 139.764, 35.322)
EXPORTS = os.environ.get("EXPORTS", WORK)


#: The day planned: the first one from tomorrow on where the requester's request gets a pass (the mock's orbits
#: start from the time it was started, so the passes move from one run to the next).
TARGET = [QDate.currentDate().addDays(1)]


def tomorrow() -> QDate:
    return TARGET[0]


def clear_bar_and_settle():
    quiet_bar()
    settle(10)


def popup_item(combo, text: str) -> QRect | None:
    """The screen rectangle of the open list's row whose text starts with `text`."""
    view = combo.view()
    model = view.model()
    rows = [model.index(r, 0) for r in range(model.rowCount())]
    found = [i for i in rows if str(i.data() or "") == text] or [i for i in rows if str(i.data() or "").startswith(text)]
    if not found:
        return None
    rect = view.visualRect(found[0])
    return QRect(view.viewport().mapToGlobal(rect.topLeft()), rect.size())


def shoot_popup(name: str, combo, owner: QWidget, top_widget: QWidget, marks: list, below: int = 8) -> None:
    """A drop-down list open under its box: the owner's width, from `top_widget` down to the list's end."""
    combo.showPopup()
    settle(10)
    popup = combo.view().window()
    top = min(global_rect(top_widget).top(), global_rect(popup).top()) - 8
    whole = global_rect(owner)
    left = min(whole.left(), global_rect(popup).left() - 4)
    right = max(whole.right(), global_rect(popup).right() + 4)
    bottom = global_rect(popup).bottom() + below
    shoot_screen(path(name), QRect(left, top, right - left, bottom - top), marks=[m(popup) if callable(m) else m for m in marks])
    combo.hidePopup()
    settle(5)


def form_rows(form, first: QWidget, last: QWidget, extra: int = 6) -> QRect:
    """The form's rows from `first` to `last`, its whole width, in the form's pixels."""
    a, b = rect_in(first, form), rect_in(last, form)
    return QRect(0, a.top() - extra, form.width(), b.bottom() - a.top() + 2 * extra)


def flow_request():
    requests = dock("SatObsRequests")
    buttons = [toolbar_button("撮像依頼"), toolbar_button("撮像予定"), toolbar_button("地点ごとの撮像予定")]
    for name, b in zip(("btn-request", "btn-schedule", "btn-places"), buttons):
        save_button(path(name), b)
    layout()
    yield 500
    quiet_bar()
    toolbar_picture("req-00-toolbar", buttons)
    layout(right=[requests], widths=(620,))
    yield 500
    fit_right(canvas, *MINE_AREA, strip=PLAN_MAP, border=70)
    yield lambda: requests.store is not None and requests.task is None and bool(requests.requests)
    yield 1500
    quiet_bar()
    # 1-1 the dock and its list.
    under = rect_in(requests.more.button, win).bottom() + 6
    shoot(path("req-01-dock"), win, marks=[(dock_title(requests, win), "1"), (table_rows(requests.table, win), "2")],
          crop=dock_and_map(requests, PLAN_MAP, bottom=under), width=WIDE)
    # 1-2 自分のグループ.
    requests.group_filter.choose("*mine*")  # 自分のグループ (core/request/groups.MINE)
    yield 800
    shoot_popup("req-02-group", requests.group_filter, requests, requests.status_filter,
                [(requests.group_filter, "1"), lambda popup: (popup_item(requests.group_filter, "自分のチーム") or global_rect(popup), "2")])
    yield 500
    # 1-3 新規….
    shoot(path("req-03-new"), requests, marks=[(requests.new_button, "1")], crop=[requests.new_button, requests.reload_button, requests.more.button], margin=(8, 6))
    requests.edit(new=True)
    form = requests.form
    yield lambda: form is not None and form.isVisible()
    form.resize(600, form.height())  # as the form fits itself (its two tabs about as tall)
    form.move(win.x() + 150, 5)
    form.name.setText(MINE)
    if form.group.findText("第1班") >= 0:
        form.group.setCurrentIndex(form.group.findText("第1班"))
    yield 500
    # 2-1 名称・番号・グループ.
    shoot(path("req-04-name"), form, marks=[(with_label(form.name, form), "1"), (union(with_label(form.management_no, form), rect_in(form.identification_no, form)), "2"),
                                            (with_label(form.group, form), "3")], crop=form_rows(form, form.name, form.group))
    # 2-2 区分・期間.
    form.category.setCurrentText("臨時")
    form.achieve.setCurrentText("期間内1回")
    form.start.setDate(QDate.currentDate())
    form.end.setDate(QDate.currentDate().addDays(7))
    yield 500
    shoot(path("req-05-when"), form, marks=[(with_label(form.category, form), "1"), (with_label(form.achieve, form), "2", "top"),
                                            (union(with_label(form.start, form), rect_in(form.end, form)), "3")],
          crop=form_rows(form, form.category, form.times_min).adjusted(0, -22, 0, 0))
    # 2-3 優先度: the list open.
    high = form.level.findText("高", Qt.MatchFlag.MatchStartsWith)
    if high >= 0:
        form.level.setCurrentIndex(high)
        form.priority.setValue(form.level.itemData(high))
    yield 300
    shoot_popup("req-06-level", form.level, form, form.level, [(form.level, "1"), lambda popup: (global_rect(popup), "")])
    # 2-4 条件 (its own tab since 2026-12-01).
    form.tabs.setCurrentIndex(1)
    form.kind.setCurrentText("光学")
    yield 500
    bar = form.tabs.tabBar()
    tab = QRect(bar.mapTo(form, bar.tabRect(1).topLeft()), bar.tabRect(1).size())
    shoot(path("req-07-cond"), form, marks=[(tab, "1", "right"), (with_label(form.kind, form), "2"), (form.tree, "3"),
                                            (union(with_label(form.ona_min, form), rect_in(form.inc_max, form), with_label(form.resolution, form), rect_in(form.cloud, form), with_label(form.systems, form)), "4")],
          crop=rect_in(form.tabs, form).adjusted(-4, -4, 4, 4))
    form.tabs.setCurrentIndex(0)
    # 2-5 範囲.
    w, south, e, n = MINE_AREA
    form._extent_drawn(QgsRectangle(w, south, e, n))
    yield lambda: form.chances_label.isVisible() and form.chances_label.text() != ""
    yield 1500
    area = form.box_button.parentWidget()
    while area is not None and not area.inherits("QGroupBox"):
        area = area.parentWidget()
    shoot(path("req-08-area"), form, marks=[(form.box_button, "1"), (union(rect_in(form.polygon_button, form), rect_in(form.selected_button, form)), "2", "top"),
                                            (form.chances_label, "3")],
          crop=rect_in(area, form).adjusted(-4, -4, 4, 4) if area is not None else None)
    canvas.setExtent(QgsRectangle(139.715, 35.288, 139.787, 35.336))
    canvas.refresh()
    yield 1500
    on_map = map_rect(canvas, w, south, e, n)
    shoot(path("req-09-area-map"), canvas, marks=[(on_map.adjusted(-6, -6, 6, 6), "1")], width=560)
    # 2-6 依頼者・メモ・保存.
    form.requester.setText("田中（第1班）")
    form.note.setPlainText("岸壁の船の入れ替わりを確認したい")
    # The form scrolled to the memo (the form grew: 「地域から…」, its rows above).
    scroll = form.findChild(QScrollArea)
    if scroll is not None:
        scroll.ensureWidgetVisible(form.note)
    yield 500
    box = form.findChildren(QDialogButtonBox)[0]
    save = box.button(QDialogButtonBox.StandardButton.Save)
    shoot(path("req-10-save"), form, marks=[(with_label(form.requester, form), "1"), (with_label(form.note, form), "2"), (save, "3")],
          crop=QRect(0, rect_in(form.requester, form).top() - 8, form.width(), rect_in(box, form).bottom() - rect_in(form.requester, form).top() + 14))
    save.click()
    yield lambda: not form.isVisible()
    yield lambda: any(r.name == MINE for r in requests.shown)
    yield 1200
    row = next(i for i, r in enumerate(requests.shown) if r.name == MINE)
    requests.table.selectRow(row)
    hide_columns(requests.table, [requests.model.headerData(c, Qt.Orientation.Horizontal) for c in range(requests.model.columnCount())],
                 ("管理番号", "識別番号"))
    yield 800
    shoot(path("req-11-saved"), requests, marks=[(table_row(requests.table, row, requests), "1"), (requests.edit_button, "2")],
          crop=[requests.status, table_rows(requests.table, requests), requests.edit_button], margin=4)
    log(f"requests shown {len(requests.shown)} mine row {row}")



#: The columns of 「撮像計画ファイル出力」 left out of its pictures, so that 結果・理由 shows in the dock's width.
PLAN_HIDDEN = ("システム", "チーム", "区分", "雲量", "枚数", "繰り上げ")
#: The same for 「撮像予定」.
SCHEDULE_HIDDEN = ("管理番号", "システム", "撮像", "依頼者")


def column_cells(table, column: int, owner: QWidget) -> QRect:
    """A column of a table view (its header and rows), in the owner's pixels."""
    header = table.horizontalHeader()
    x = header.sectionViewportPosition(column)
    width = header.sectionSize(column)
    rows = table_rows(table, owner)
    left = moved(QRect(x, 0, width, 1), table.viewport(), owner).left()
    return QRect(left, rows.top(), width, rows.height())


def flow_plan():
    from mikage.ui.plan_file_dock import COLUMNS

    files = dock("SatObsPlanFiles")
    schedule = dock("SatObsSchedule")
    buttons = [toolbar_button("撮像計画ファイル出力"), toolbar_button("撮像予定")]
    for name, b in zip(("btn-plan-files", "btn-schedule"), buttons):
        save_button(path(name), b)
    layout()
    yield 500
    quiet_bar()
    toolbar_picture("plan-00-toolbar", buttons)
    layout(right=[files], widths=(780,))
    yield 500
    fit_right(canvas, *MINE_AREA, strip=PLAN_MAP, border=70)
    yield lambda: files.store is not None
    from mikage.core.request.daily import TAKEN

    files.day.setDate(QDate.currentDate().addDays(1))
    yield 500
    # 1-1 対象日・計算 (before the first run).
    shoot(path("plan-01-day"), files, marks=[(with_label(files.day, files), "1"), (files.run_button, "2", "top")],
          crop=union(with_label(files.day, files), rect_in(files.quota_button, files)).adjusted(-38, -30, 8, 8))
    for ahead in range(1, 8):
        files.day.setDate(QDate.currentDate().addDays(ahead))
        files.plan = None
        yield 300
        files.run()
        yield lambda: files.plan is not None and files.task is None
        if any(c.request.name == MINE and c.result == TAKEN for c in files.plan.candidates):
            break
    TARGET[0] = files.day.date()
    log(f"target day {TARGET[0].toString('yyyy-MM-dd')}")
    hide_columns(files.table, COLUMNS, PLAN_HIDDEN)
    yield 2000
    quiet_bar()
    log(f"plan candidates {len(files.plan.candidates)} status {files.status.text()}")
    model = files.table.model()
    for r in range(model.rowCount()):
        log("  " + " | ".join(str(model.index(r, c).data() or "") for c in range(model.columnCount())))
    # 1-2 結果: the status line and the list.
    under = rect_in(files.on_map, win).bottom() + 8
    shoot(path("plan-02-calc"), win, marks=[(files.status, "1"), (table_rows(files.table, win), "2")],
          crop=dock_and_map(files, PLAN_MAP, bottom=under), width=WIDE)
    # 1-2 最適化: the button before, and what it did.
    top = [with_label(files.day, files), files.run_button, files.again_button]
    shoot(path("plan-14-improve"), files, marks=[(files.run_button, "1", "top")], crop=[*top, files.status], margin=(8, 30))
    files.improve()
    yield lambda: files.task is None
    log(f"improved {files.improved_line.text()}")
    assert any(c.request.name == MINE and c.result == TAKEN for c in files.plan.candidates), "the example request is left out"
    yield 500
    shoot(path("plan-15-improved"), files, marks=[(files.run_button, "1", "top"), (files.improved_line, "2")],
          crop=[*top, files.back_button, files.improved_line], margin=(8, 30))
    # 2-1 一覧: 採用 column.
    shoot(path("plan-03-table"), files, marks=[(column_cells(files.table, COLUMNS.index("採用"), files), "1", "top")],
          crop=[files.status, table_rows(files.table, files)], margin=(4, 30))
    # 2-2 地図に表示.
    files.on_map.setChecked(True)
    files.draw()
    yield 500
    shoot(path("plan-04-on-map"), files, marks=[(files.on_map, "1")], crop=[files.on_map], margin=(260, 8))
    canvas.setExtent(QgsRectangle(139.55, 35.17, 139.95, 35.43))
    canvas.refresh()
    yield 2000
    shoot(path("plan-05-map"), canvas, width=WIDE)
    # 3 書き出し: the files of each system, after asking (the settings' folder, shown as a user's).
    whole = files.own_folders.text().replace("\u200b", "")
    files.own_folders.setText(whole.replace(EXPORTS.replace("\\", "/"), SHOWN_FOLDER))
    settle(5)
    row = moved(files.own_folders.rect(), files.own_folders, files).united(moved(files.write_button.rect(), files.write_button, files))
    shoot(path("plan-06-write"), files, marks=[(files.own_folders, "1"), (files.write_button, "2")],
          crop=QRect(0, row.top() - 30, files.width(), row.height() + 60))
    times = {str(model.index(r, COLUMNS.index("依頼")).data()): str(model.index(r, COLUMNS.index("撮像時刻")).data() or "") for r in range(model.rowCount())}
    later(lambda: files.write(ask=True))
    yield lambda: isinstance(modal(), QMessageBox)
    yield 500
    box = modal()
    box.setText(box.text().replace(EXPORTS.replace("\\", "/"), SHOWN_FOLDER).replace(EXPORTS, SHOWN_FOLDER))
    box.adjustSize()
    settle(5)
    yes = go_button(box)
    shoot(path("plan-07-confirm"), box, marks=[(yes, "1")])
    yes.click()
    yield lambda: modal() is None
    yield lambda: files.task is None
    yield 2500
    quiet_bar()
    shoot(path("plan-08-written"), files, marks=[(files.status, "1")], crop=[files.status, table_rows(files.table, files)], margin=4)
    log("written: " + ", ".join(sorted(os.listdir(EXPORTS))))
    # 4 採否: the optical system answers in its file; the other one is told by phone (by hand).
    answer = write_answer(times)
    layout(right=[schedule], widths=(SCHEDULE_WIDTH,))
    yield 500
    fit_right(canvas, *MINE_AREA, strip=PLAN_MAP, border=70)
    yield lambda: schedule.store is not None
    schedule.group_filter.choose([])
    schedule.set_day(tomorrow().toPyDate())
    yield lambda: schedule.task is None and schedule.day is not None
    yield 1500
    hide_columns(schedule.table, schedule_columns(), SCHEDULE_HIDDEN)
    yield 500
    quiet_bar()
    under = rect_in(schedule.import_button, win).bottom() + 8
    shoot(path("plan-09-schedule"), win, marks=[(schedule.calendar, "1"), (table_rows(schedule.table, win), "2"), (schedule.import_button, "3")],
          crop=dock_and_map(schedule, PLAN_MAP, bottom=under), width=WIDE)
    later(lambda: schedule.import_file(path=answer, ask=True))
    yield lambda: isinstance(modal(), QMessageBox)
    yield 500
    box = modal()
    yes = go_button(box)
    shoot(path("plan-10-import"), box, marks=[(yes, "1")])
    yes.click()
    yield lambda: modal() is None
    yield lambda: schedule.task is None
    yield 2500
    log(f"schedule rows {[(r.name, getattr(r, 'adoption', '')) for r in schedule.shown]}")
    hide_columns(schedule.table, schedule_columns(), SCHEDULE_HIDDEN)
    yield 500
    taken = [i for i, r in enumerate(schedule.shown) if getattr(r, "adoption", "") == "採用"]
    waiting = [i for i, r in enumerate(schedule.shown) if r.name == BY_PHONE and getattr(r, "adoption", "") == "不明"]
    marks = []
    if waiting:
        marks.append((table_row(schedule.table, waiting[0], schedule), "1"))
    if taken:
        marks.append((union(*[table_row(schedule.table, i, schedule) for i in taken]), "2"))
    shoot(path("plan-11-imported"), schedule, marks=marks, crop=[schedule.status, table_rows(schedule.table, schedule)], margin=4)
    # 5 手入力.
    if waiting:
        schedule.table.selectRow(waiting[0])
        schedule.reason.setText("電話で確認（競合）")
        schedule.reason.setCursorPosition(0)
        yield 500
        shoot(path("plan-12-by-hand"), schedule, marks=[(table_row(schedule.table, waiting[0], schedule), "1"), (schedule.reason, "2", "top"),
                                                         (schedule.reject_button, "3", "top")],
              crop=[schedule.table, schedule.adopt_button, schedule.reason], margin=4)
        schedule.answer("不採用")
        yield lambda: schedule.task is None
        yield 2000
    hide_columns(schedule.table, schedule_columns(), SCHEDULE_HIDDEN)
    yield 500
    rejected = [i for i, r in enumerate(schedule.shown) if r.name == BY_PHONE]
    if rejected:
        schedule.table.selectRow(rejected[0])
        yield 500
    shoot(path("plan-13-answered"), schedule, marks=([(table_row(schedule.table, rejected[0], schedule), "1")] if rejected else []) +
          [(schedule.wait_button, "2", "top")],
          crop=[schedule.status, table_rows(schedule.table, schedule), schedule.adopt_button, schedule.reason], margin=4)


def go_button(box: QMessageBox):
    """The button that goes on: はい, or the action's own button (「取り込み」 and the like, ui/docks.ask_no with `yes`)."""
    yes = box.button(QMessageBox.StandardButton.Yes)
    if yes is not None:
        return yes
    return next(b for b in box.buttons() if box.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole)


#: 「撮像予定」 wide enough for its calendar and the columns shown.
SCHEDULE_WIDTH = 800


def schedule_columns():
    from mikage.ui.schedule_dock import COLUMNS

    return COLUMNS


#: The request whose answer comes by phone (put in by hand); the system's file answers the others.
BY_PHONE = "木更津 臨時"


def write_answer(times: dict) -> str:
    """The optical system's answer to the file written, as the mock's system would send it back: all taken but one."""
    import csv
    written = sorted((os.path.join(EXPORTS, n) for n in os.listdir(EXPORTS) if n.lower().endswith(".csv")), key=os.path.getmtime)
    rows = []
    if written:
        with open(written[-1], encoding="cp932", newline="") as f:
            rows = list(csv.DictReader(f))
    out = os.path.join(WORK, "MOCK-OPT_回答_" + tomorrow().toString("yyyyMMdd") + ".csv")
    day = tomorrow().toString("yyyy/MM/dd")
    with open(out, "w", encoding="cp932", newline="") as f:
        w = csv.writer(f)
        w.writerow(["依頼ID", "判定", "理由", "撮像予定"])
        for r in rows:
            name = r.get("名称", "")
            if name and name != BY_PHONE:
                w.writerow([r.get("依頼ID", ""), "○", "", f"{day} {times.get(name) or '10:30'}"])
    with open(out, encoding="cp932") as f:
        log(f"answer from {written[-1] if written else None}: {f.read()}")
    return out


def calendar_cell(calendar, day: QDate, owner: QWidget) -> QRect | None:
    """The day's cell in a calendar widget (its month shown), in the owner's pixels."""
    from qgis.PyQt.QtWidgets import QTableView

    view = calendar.findChild(QTableView)
    if view is None:
        return None
    model = view.model()
    hits = []
    for r in range(1, model.rowCount()):
        for c in range(model.columnCount()):
            if str(model.index(r, c).data() or "") == str(day.day()):
                hits.append(model.index(r, c))
    if not hits:
        return None
    # A day number can show twice (the month before or after, in grey): the first for early days, the last for late ones.
    index = hits[0] if day.day() < 15 else hits[-1]
    return moved(view.visualRect(index), view.viewport(), owner)


def flow_check():
    schedule = dock("SatObsSchedule")
    places = dock("SatObsPlaceSchedule")
    layout(right=[schedule], widths=(SCHEDULE_WIDTH,))
    yield 500
    fit_right(canvas, *MINE_AREA, strip=PLAN_MAP, border=70)
    yield lambda: schedule.store is not None
    schedule.set_day(tomorrow().toPyDate())
    yield lambda: schedule.task is None
    yield 1000
    schedule.table.clearSelection()
    hide_columns(schedule.table, schedule_columns(), SCHEDULE_HIDDEN)
    yield 1000
    quiet_bar()
    # 5-1 the dock: calendar and list.
    under = below_rows(schedule.table, 40)
    shoot(path("check-01-dock"), win, marks=[(schedule.calendar, "1"), (table_rows(schedule.table, win), "2")],
          crop=dock_and_map(schedule, PLAN_MAP, bottom=under), width=WIDE)
    # 5-2 the calendar: today chosen for the picture, so that the day planned shows its colour.
    schedule.calendar.blockSignals(True)
    schedule.calendar.setSelectedDate(QDate.currentDate())
    schedule.calendar.setCurrentPage(tomorrow().year(), tomorrow().month())  # (on a month's last day: the next month's page)
    settle(10)
    cell = calendar_cell(schedule.calendar, tomorrow(), schedule)
    shoot(path("check-02-calendar"), schedule, marks=[(cell, "1", "top")] if cell is not None else [], crop=[schedule.calendar], margin=(2, 2))
    schedule.calendar.setSelectedDate(tomorrow())
    schedule.calendar.blockSignals(False)
    # 5-3 自分のグループ.
    schedule.group_filter.choose("*mine*")  # 自分のグループ (core/request/groups.MINE)
    yield 1000
    shoot_popup("check-03-group", schedule.group_filter, schedule, schedule.group_filter,
                [(schedule.group_filter, "1"), lambda popup: (popup_item(schedule.group_filter, "自分のチーム") or global_rect(popup), "2")])
    mine = [i for i, r in enumerate(schedule.shown) if r.name == MINE]
    if mine:
        schedule.table.selectRow(mine[0])
    hide_columns(schedule.table, schedule_columns(), SCHEDULE_HIDDEN)
    yield 1500
    # Choosing the row moved the map to the request: back into the part of the map shown.
    fit_right(canvas, *MINE_AREA, strip=PLAN_MAP, border=70)
    yield 1000
    quiet_bar()
    # 6 the row.
    shoot(path("check-04-row"), schedule, marks=[(table_row(schedule.table, mine[0], schedule), "1")] if mine else [],
          crop=[schedule.status, table_rows(schedule.table, schedule)], margin=4)
    # 6 見送り: the states' list open.
    shoot_popup("check-05-state", schedule.state_filter, schedule, schedule.state_filter,
                [(schedule.state_filter, "1"), lambda popup: (popup_item(schedule.state_filter, "見送り") or global_rect(popup), "2")])
    # 7 地点ごとの撮像予定: the request's place on a timeline.
    layout(right=[schedule], widths=(SCHEDULE_WIDTH,), bottom=[places])
    win.resizeDocks([places], [300], Qt.Orientation.Vertical)
    w, south, e, n = MINE_AREA
    places.add_point((w + e) / 2, (south + n) / 2, "岸壁の沖")
    yield lambda: getattr(places, "task", None) is None
    yield 2500
    shoot(path("check-06-places"), places, marks=[(places.pick, "1", "top"), (places.timeline, "2")])
    log("check done")


# --- 2'. たくさんの場所をまとめて依頼する（レイヤーから取り込み）. Last: its requests would change the plan's pictures. ---------

#: The places of the requester's layer: name, 管理番号, outline (lon, lat).
PLACES = [
    ("北の岸壁", "K-101", [(139.736, 35.331), (139.757, 35.329), (139.760, 35.341), (139.744, 35.346), (139.734, 35.340)]),
    ("中の岸壁", "K-102", [(139.768, 35.300), (139.790, 35.298), (139.792, 35.314), (139.771, 35.316)]),
    ("南の錨地", "K-103", [(139.735, 35.262), (139.761, 35.258), (139.766, 35.276), (139.748, 35.284), (139.733, 35.276)]),
]


def places_layer() -> QgsVectorLayer:
    """The requester's own layer of places to watch (a scratch layer with a name and a number)."""
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326", "見たい岸壁", "memory")
    provider = layer.dataProvider()
    provider.addAttributes([QgsField("名称", QVariant.String), QgsField("管理番号", QVariant.String)])
    layer.updateFields()
    for name, number, ring in PLACES:
        f = QgsFeature(layer.fields())
        f.setAttributes([name, number])
        f.setGeometry(QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring + ring[:1]]]))
        provider.addFeature(f)
    layer.updateExtents()
    symbol = layer.renderer().symbol()
    symbol.setColor(QColor(124, 58, 237, 60))
    symbol.symbolLayer(0).setStrokeColor(QColor("#7c3aed"))
    symbol.symbolLayer(0).setStrokeWidth(0.6)
    label = QgsPalLayerSettings()
    label.fieldName = "名称"
    text = QgsTextFormat()
    text.setSize(9)
    text.buffer().setEnabled(True)
    label.setFormat(text)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(label))
    layer.setLabelsEnabled(True)
    QgsProject.instance().addMapLayer(layer)
    return layer


def flow_layer():
    requests = dock("SatObsRequests")
    layout(right=[requests], widths=(620,))
    yield lambda: requests.store is not None and requests.task is None and bool(requests.requests)
    layer = places_layer()
    iface.setActiveLayer(layer)
    xs = [x for _n, _k, ring in PLACES for x, _y in ring]
    ys = [y for _n, _k, ring in PLACES for _x, y in ring]
    yield 500
    fit_right(canvas, min(xs), min(ys), max(xs), max(ys), strip=PLAN_MAP, border=40)
    yield 1500
    quiet_bar()
    shoot(path("imp-01-layer"), win, marks=[(requests.more.button, "1", "top")], crop=dock_and_map(requests, PLAN_MAP), width=WIDE)
    dialog = requests.import_layer(layer)
    yield lambda: dialog.isVisible()
    dialog.point_km.setValue(1.0)
    yield 500
    shoot(path("imp-02-choose"), dialog, marks=[(with_label(dialog.layer, dialog), "1"), (with_label(dialog.name_field, dialog), "2"),
                                                (with_label(dialog.management_field, dialog), "3")])
    shoot(path("imp-03-next"), dialog, marks=[(dialog.selected_only, "1"), (with_label(dialog.point_km, dialog), "2"), (dialog.simple, "3"), (dialog.ok, "4")])
    dialog.ok.click()
    yield lambda: requests.form is not None and requests.form.isVisible() and requests.form.batch is not None
    form = requests.form
    form.resize(600, form.height())  # as the form fits itself (its two tabs about as tall)
    form.move(win.x() + 150, 5)
    if form.group.findText("第1班") >= 0:
        form.group.setCurrentIndex(form.group.findText("第1班"))
    form.start.setDate(QDate.currentDate())
    form.end.setDate(QDate.currentDate().addDays(30))
    middle = form.level.findText("中", Qt.MatchFlag.MatchStartsWith)
    if middle >= 0:
        form.level.setCurrentIndex(middle)
        form.priority.setValue(form.level.itemData(middle))
    form.kind.setCurrentText("光学")
    form.requester.setText("田中（第1班）")
    yield 1500
    shoot(path("imp-04-form"), form, marks=[(with_label(form.name, form), "1"), (with_label(form.category, form), "2"),
                                            (union(with_label(form.start, form), rect_in(form.end, form)), "3")],
          crop=form_rows(form, form.name, form.level))
    box = form.findChildren(QDialogButtonBox)[0]
    save = box.button(QDialogButtonBox.StandardButton.Save)
    a = rect_in(form.area_label, form)
    shoot(path("imp-05-area"), form, marks=[(form.area_label, "1"), (save, "2")],
          crop=QRect(0, a.top() - 40, form.width(), rect_in(box, form).bottom() - a.top() + 46))
    # The areas taken in, in orange on the map (behind the form).
    shoot(path("imp-06-map"), canvas, width=560)
    save.click()
    yield lambda: not form.isVisible()
    yield lambda: requests.task is None and sum(r.name in [p[0] for p in PLACES] for r in requests.shown) == len(PLACES)
    yield 1500
    rows = [i for i, r in enumerate(requests.shown) if r.name in [p[0] for p in PLACES]]
    requests.table.clearSelection()
    for i in rows:
        requests.table.selectionModel().select(requests.model.index(i, 0), requests.table.selectionModel().SelectionFlag.Select
                                                | requests.table.selectionModel().SelectionFlag.Rows)
    hide_columns(requests.table, [requests.model.headerData(c, Qt.Orientation.Horizontal) for c in range(requests.model.columnCount())],
                 ("識別番号",))
    yield 800
    shoot(path("imp-07-saved"), requests, marks=[(requests.status, "1"), (union(*[table_row(requests.table, i, requests) for i in rows]), "2"),
                                                 (requests.more.button, "3", "top")],
          crop=[requests.status, table_rows(requests.table, requests), requests.more.button], margin=4)
    log(f"imported: {requests.status.text()}")

# --- 4. 共有の関心地域を直す（全員）. Last: it changes the sample's areas and adds a request linked to one. -------------

#: The part of the map shown beside the 関心地域・地点 dock.
AREA_MAP = 420
#: The width of the 関心地域・地点 dock in these pictures.
AREA_DOCK = 470
#: 長浦港 (the sample's area of interest only) as it is redrawn, a vertex moved, a part added; 走水, a new area (lon, lat).
REDRAWN = [(139.733, 35.299), (139.751, 35.297), (139.755, 35.308), (139.746, 35.315), (139.734, 35.313)]
MOVED_FROM, MOVED_TO = (139.755, 35.308), (139.760, 35.305)
EXTRA_PART = [(139.762, 35.317), (139.772, 35.316), (139.773, 35.324), (139.763, 35.325)]
NEW_AREA = [(139.775, 35.276), (139.790, 35.274), (139.794, 35.286), (139.781, 35.291)]
#: One's own area (自分), made 共有 (not `MINE`: that is the request's name of flow_request, read by the flows after it).
MY_AREA = [(139.800, 35.250), (139.815, 35.248), (139.818, 35.260), (139.803, 35.262)]
#: The file of 取り込み…: 長浦港 by its 管理番号 (updated), 猿島 (new), 横須賀本港 by name only (not taken in at first).
IMPORT_NAME = "港湾施設_2026-12.geojson"


def box_of(points) -> tuple:
    xs, ys = [x for x, _y in points], [y for _x, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def fit_in(west: float, south: float, east: float, north: float, rect: QRect, border: int = 30) -> None:
    """The map moved and zoomed so that this area is in `rect` (the canvas's pixels)."""
    inner = rect.adjusted(border, border, -border, -border)
    unit = max((east - west) / max(1, inner.width()), (north - south) / max(1, inner.height()))
    centre = inner.center()
    left = (west + east) / 2 - centre.x() * unit
    top = (south + north) / 2 + centre.y() * unit
    canvas.setExtent(QgsRectangle(left, top - canvas.height() * unit, left + canvas.width() * unit, top))
    canvas.refresh()


def band_of(top: int, bottom: int) -> QRect:
    """The map's part beside the dock between these rows of the window, in the canvas's pixels."""
    origin = canvas.mapTo(win, canvas.rect().topLeft())
    return QRect(0, top - origin.y(), AREA_MAP, bottom - top)


def on_window(west: float, south: float, east: float, north: float, grow: int = 8) -> QRect:
    """An area of the map in the window's pixels (a red frame around it)."""
    return map_rect(canvas, west, south, east, north).translated(canvas.mapTo(win, canvas.rect().topLeft())).adjusted(-grow, -grow, grow, grow)


def beside(d: QDockWidget, top: int, bottom: int) -> QRect:
    """The dock and the map beside it, between these rows of the window."""
    r = rect_in(d, win)
    return QRect(r.left(), top, r.width() + AREA_MAP, bottom - top)


def mock_base() -> str:
    """The mock's services (as the settings file has them)."""
    with open(os.path.join(WORK, "config.jsonc"), encoding="utf-8") as f:
        return re.search(r"https?://[^\"\s]+?/arcgis/rest/services", f.read()).group(0)


def add_linked_request(area) -> None:
    """A request made from 長浦港 that follows its shape (地域の形に合わせる), straight into the mock's ledger."""
    now = int(time.time() * 1000)
    day = 86400 * 1000
    attributes = {"REQ_ID": str(uuid.uuid4()), "REQ_NAME": f"{area.name} 定点", "MANAGEMENT_NO": "M-0101", "REQUEST_GROUP": "第2班",
                  "CATEGORY": "定点", "ACHIEVE": "毎回", "START_AT": now - day, "END_AT": now + 30 * day, "REPEAT": "毎日", "STATUS": "有効",
                  "PRIORITY": 200, "BOOST": 0, "KIND": "光学", "SERIES": "", "LOOK_SIDE": "任意", "ORBIT_DIR": "任意", "TIME_OF_DAY": "任意",
                  "CLOUD_NO_GO": 60, "SHAPE_KIND": "範囲", "REQUESTER": "田中", "NAMED_AREA_ID": area.id, "AREA_FOLLOW": 1,
                  "CREATED_AT": now, "UPDATED_AT": now}
    body = urllib.parse.urlencode({"f": "json", "adds": json.dumps([{"attributes": attributes, "geometry": {"rings": area.rings}}])}).encode()
    with urllib.request.urlopen(mock_base() + "/Requests/FeatureServer/0/applyEdits", body, timeout=10) as r:
        log("linked request: " + r.read().decode("utf-8")[:200])


def write_import_file() -> str:
    """The file another section sent (GeoJSON): 名称・管理番号・区分・備考."""
    def feature(name, number, category, note, ring):
        return {"type": "Feature", "properties": {"名称": name, "管理番号": number, "区分": category, "備考": note},
                "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in ring + ring[:1]]]}}

    features = [
        feature("長浦港", "NA-000103", "軍港", "2026-12 岸壁の延長を反映",
                [(139.733, 35.299), (139.753, 35.296), (139.762, 35.305), (139.748, 35.316), (139.734, 35.313)]),
        feature("猿島", "", "", "無人島", [(139.709, 35.295), (139.716, 35.294), (139.717, 35.302), (139.710, 35.303)]),
        feature("横須賀本港", "", "軍港", "", [(139.736, 35.286), (139.764, 35.286), (139.764, 35.314), (139.736, 35.314)]),
    ]
    out = os.path.join(WORK, IMPORT_NAME)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
    return out


def scroll_to(d: QDockWidget, widget: QWidget) -> None:
    """The dock's body scrolled so that the widget is in view (the 共有 tab with its form is taller than the dock)."""
    for area in d.findChildren(QScrollArea):
        if area.widget() is not None and area.widget().isAncestorOf(widget):
            area.ensureWidgetVisible(widget, 0, 0)
    settle(5)


def tree_row(tree, item, owner: QWidget) -> QRect:
    """A tree's row as far as the tree shows it (not the columns scrolled out of view), in the owner's pixels."""
    view = tree.viewport()
    r = tree.visualItemRect(item).intersected(view.rect())
    return moved(QRect(0, r.top(), view.width(), r.height()), view, owner)


def hover(x: float, y: float) -> None:
    """The mouse over this point of the map (the map tool's own move: QGIS's vertex tool shows the vertex under it)."""
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent

    p = canvas.getCoordinateTransform().transform(x, y)
    event = QgsMapMouseEvent(canvas, QEvent.Type.MouseMove, QPoint(int(p.x()), int(p.y())), Qt.MouseButton.NoButton,
                             Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    canvas.mapTool().canvasMoveEvent(event)
    canvas.refresh()


def form_band(panel) -> tuple:
    """The window's rows from the form's top to the line under it (what was said)."""
    return rect_in(panel.form, win).top() - 6, rect_in(panel.status, win).bottom() + 8


def close_follow(requests) -> None:
    d = getattr(requests, "follow_dialog", None)
    if d is not None and d.isVisible():
        d.close()


def saved(panel, name: str):
    """Waiting for a save of that area (and what followed it: the records' rules, the requests)."""
    def done():
        return not panel._saving and not panel._rules_running and panel.status.text().startswith(f"「{name}」を保存") \
            and "…" not in panel.status.text()
    return done


def flow_areas():
    interests = dock("SatObsInterests")
    panel = interests.org
    requests = dock("SatObsRequests")
    # 1-1 メニュー 基礎情報 ▸ 地名・共有の関心地域.
    layout()
    canvas.setExtent(QgsRectangle(139.70, 35.26, 139.80, 35.34))
    canvas.refresh()
    yield 800
    quiet_bar()
    sub = next(m for m in plugin()._submenus if m.title().replace("&", "").startswith("基礎情報"))
    sub.popup(win.mapToGlobal(QPoint(380, 140)))
    yield 700
    entry = next(a for a in sub.actions() if a.text() == "地名・共有の関心地域")
    sub.setActiveAction(entry)
    yield 400
    r = sub.actionGeometry(entry)
    shoot_screen(path("area-00-menu"), global_rect(sub).adjusted(-40, -6, 6, 6),
                 marks=[(QRect(sub.mapToGlobal(r.topLeft()), r.size()), "1")])
    sub.hide()
    yield 300
    plugin().run_menu_entry("地名・共有の関心地域")
    yield 500
    layout(left=[interests], widths=(AREA_DOCK,))
    interests.tabs.setCurrentWidget(panel)
    yield lambda: panel.book.list is not None and not panel.book.loading
    if not panel.buttons["map"].isChecked():
        panel.buttons["map"].setChecked(True)
    yield lambda: any(layer.name() == "共有の関心地域" for layer in QgsProject.instance().mapLayers().values())
    yield lambda: requests.store is not None
    fit_in(139.70, 35.26, 139.80, 35.34, band_of(rect_in(interests, win).top(), rect_in(interests, win).top() + 560))
    yield 1500
    quiet_bar()
    d = rect_in(interests, win)
    tab = interests.tabs.tabBar()
    last = panel.tree.topLevelItem(panel.tree.topLevelItemCount() - 1)
    while last.childCount() and last.isExpanded():
        last = last.child(last.childCount() - 1)
    rows = rect_in(panel.tree, win)
    rows.setBottom(tree_row(panel.tree, last, win).bottom() + 6)
    fit_in(139.70, 35.26, 139.80, 35.34, band_of(d.top() - 2, rows.bottom() + 40), border=12)
    yield 1500
    shoot(path("area-01-dock"), win, marks=[(moved(tab.tabRect(1), tab, win), "1", "right"), (panel.search, "2"), (rows, "3")],
          crop=beside(interests, d.top() - 2, rows.bottom() + 40), width=WIDE, pad=30)
    # 1-2 探して選ぶ: 長浦港 (numbered NA-000103 by the mock as it started).
    nagaura = next(a for a in panel.book.areas if a.name == "長浦港")
    panel.search.setText("長浦")
    yield 600
    panel.choose(nagaura.key)
    yield lambda: panel.form.isVisible() and panel.draft is not None and panel.draft.name == "長浦港"
    yield 800
    top = rect_in(panel.search, win).top() - 6
    form = rect_in(panel.form, win)
    shoot(path("area-02-choose"), win, marks=[(panel.search, "1"), (tree_row(panel.tree, panel._items[nagaura.key], win), "2"),
                                              (QRect(form.left(), form.top(), form.width(), 24), "3")],
          crop=QRect(d.left(), top, d.width(), form.top() + 60 - top), pad=30)
    # 2-1 基本: 名前・種類・カテゴリー.
    panel.kind.setCurrentIndex(max(0, panel.kind.findData("港")))
    scroll_to(interests, panel.status)
    yield 500
    form = rect_in(panel.form, win)
    page = panel.form_tabs
    shoot(path("area-03-basic"), win, marks=[(with_label(panel.name, win, "名前"), "1"), (with_label(panel.rows["kind"][1], win, "種類"), "2"),
                                             (with_label(panel.category, win, "カテゴリー"), "3")],
          crop=QRect(d.left(), form.top() - 4, d.width(), rect_in(page, win).bottom() - form.top() + 10), pad=30)
    # 2-2 詳細: 担当チーム・重要度.
    panel.form_tabs.setCurrentIndex(1)
    scroll_to(interests, panel.status)
    yield 400
    panel.owner_group.setEditText("第1班")
    panel.priority.setValue(150)
    yield 500
    shoot(path("area-04-detail"), win, marks=[(moved(page.tabBar().tabRect(1), page.tabBar(), win), "1", "top"),
                                              (with_label(panel.owner_group, win, "担当チーム"), "2"), (with_label(panel.priority, win, "重要度"), "3")],
          crop=QRect(d.left(), form.top() - 4, d.width(), rect_in(page, win).bottom() - form.top() + 10), pad=30)
    # 2-3 保存.
    panel.save()
    yield saved(panel, "長浦港")
    scroll_to(interests, panel.status)
    yield 600
    shoot(path("area-05-saved"), win, marks=[(panel.save_button, "1"), (panel.status, "2")],
          crop=QRect(d.left(), rect_in(panel.save_button, win).top() - 8, d.width(),
                     rect_in(panel.status, win).bottom() - rect_in(panel.save_button, win).top() + 16), pad=30)
    log("saved: " + panel.status.text())
    panel.form_tabs.setCurrentIndex(0)
    # A request made from 長浦港 that follows its shape (for 11. 保存のあと).
    nagaura = panel.book.find(nagaura.key)
    add_linked_request(nagaura)
    reloaded = []
    requests.reload(lambda: reloaded.append(1))
    yield lambda: reloaded
    panel.render()
    panel.choose(nagaura.key)
    yield 600
    # 3-1 形を描き直す.
    panel.redraw_button.setChecked(True)
    scroll_to(interests, panel.status)
    yield 300
    top, bottom = form_band(panel)
    west, south, east, north = box_of(REDRAWN + [(139.735, 35.300), (139.750, 35.312)])
    fit_in(west, south, east, north, band_of(top, bottom), border=60)
    yield 1200
    draw_polygon(panel, REDRAWN)
    yield 800
    shoot(path("area-06-redraw"), win, marks=[(panel.redraw_button, "1"), (on_window(west, south, east, north, 12), "2", "top")],
          crop=beside(interests, top, bottom), width=WIDE)
    panel.draw_tool.points = []
    panel.draw_tool._show()
    panel._drawn([list(p) for p in REDRAWN])
    yield 1000
    shoot(path("area-07-redrawn"), win, marks=[(panel.shape, "1"), (panel.save_button, "2")],
          crop=beside(interests, top, bottom), width=WIDE)
    # 3-2 保存: the records' rules and the request that follows (11.).
    panel.save()
    yield saved(panel, "長浦港")
    yield lambda: getattr(requests, "follow_dialog", None) is not None and requests.follow_dialog.isVisible()
    yield 1000
    log("redrawn: " + panel.status.text())
    scroll_to(interests, panel.status)
    s = rect_in(panel.status, win)
    shoot(path("area-08-after-save"), win, marks=[(panel.status, "1")], crop=QRect(d.left(), s.top() - 8, d.width(), s.height() + 16), pad=30)
    follow = requests.follow_dialog
    follow.resize(760, 300)
    follow.move(win.x() + 200, win.y() + 120)
    yield 800
    shoot(path("area-09-follow"), follow)
    close_follow(requests)
    yield 400
    # 4. 頂点を編集: one vertex moved.
    panel.vertex_button.setChecked(True)
    yield lambda: panel._edit_layer is not None
    scroll_to(interests, panel.status)
    west, south, east, north = box_of(REDRAWN + [MOVED_TO])
    fit_in(west, south, east, north, band_of(top, bottom), border=60)
    yield 1200
    layer = panel._edit_layer
    feature = next(layer.getFeatures())
    vertex = feature.geometry().closestVertex(QgsPointXY(*MOVED_FROM))[1]
    layer.moveVertex(MOVED_TO[0], MOVED_TO[1], feature.id(), vertex)
    canvas.refresh()
    yield 1000
    hover(*MOVED_TO)
    yield 1500
    hover(MOVED_TO[0] - 0.0004, MOVED_TO[1])
    yield 300
    hover(*MOVED_TO)
    yield 1000
    shoot(path("area-10-vertex"), win, marks=[(panel.vertex_button, "1"), (on_window(MOVED_TO[0] - 0.0012, MOVED_TO[1] - 0.0012, MOVED_TO[0] + 0.0012,
                                                                                    MOVED_TO[1] + 0.0012, 6), "2", "right")],
          crop=beside(interests, top, bottom), width=WIDE)
    panel.vertex_button.setChecked(False)
    yield 600
    log("vertex: " + panel.shape.text())
    panel.save()
    yield saved(panel, "長浦港")
    yield 1500
    close_follow(requests)
    # 5. 部分を足す・部分を消す.
    panel.add_part_button.setChecked(True)
    scroll_to(interests, panel.status)
    yield 300
    west, south, east, north = box_of(REDRAWN + EXTRA_PART)
    fit_in(west, south, east, north, band_of(top, bottom), border=50)
    yield 1200
    draw_polygon(panel, EXTRA_PART)
    yield 800
    shoot(path("area-11-add-part"), win, marks=[(panel.add_part_button, "1"), (on_window(*box_of(EXTRA_PART), 10), "2", "top")],
          crop=beside(interests, top, bottom), width=WIDE)
    panel.draw_tool.points = []
    panel.draw_tool._show()
    panel._drawn([list(p) for p in EXTRA_PART])
    yield 1000
    shoot(path("area-12-parts"), win, marks=[(panel.shape, "1"), (panel.status, "2")], crop=beside(interests, top, bottom), width=WIDE)
    log("parts: " + panel.shape.text() + " / " + panel.status.text())
    panel.remove_part_button.setChecked(True)
    yield 600
    shoot(path("area-13-remove-part"), win, marks=[(panel.remove_part_button, "1"), (on_window(*box_of(EXTRA_PART), 10), "2", "top")],
          crop=beside(interests, top, bottom), width=WIDE)
    xs, ys = box_of(EXTRA_PART)[0::2], box_of(EXTRA_PART)[1::2]
    panel._part_clicked(QgsPointXY(sum(xs) / 2, sum(ys) / 2))
    yield 500
    log("removed: " + panel.status.text())
    panel.cancel()
    yield 500
    # 6. 新しい地域: 走水.
    panel.search.setText("")
    yield 400
    panel.buttons["new"].setChecked(True)
    yield 300
    t = rect_in(panel.tree, win)
    b = rect_in(panel.buttons["new"], win)
    fit_in(*box_of(NEW_AREA), band_of(t.top(), b.bottom()), border=60)
    yield 1200
    draw_polygon(panel, NEW_AREA)
    yield 800
    shoot(path("area-14-new"), win, marks=[(panel.buttons["new"], "1"), (on_window(*box_of(NEW_AREA), 10), "2", "top")],
          crop=beside(interests, t.top() - 4, b.bottom() + 8), width=WIDE)
    panel.draw_tool.points = []
    panel.draw_tool._show()
    panel._drawn([list(p) for p in NEW_AREA])
    yield lambda: panel.form.isVisible() and panel.draft is not None and panel.draft.oid is None
    panel.name.setText("走水")
    panel.kana.setText("はしりみず")
    panel.kind.setCurrentIndex(max(0, panel.kind.findData("港")))
    panel.category.setCurrentIndex(max(0, panel.category.findData("PORT")))
    panel._form_edited()
    scroll_to(interests, panel.status)
    yield 600
    form = rect_in(panel.form, win)
    shoot(path("area-15-new-form"), win, marks=[(QRect(form.left(), form.top(), form.width(), 24), "1"), (with_label(panel.name, win, "名前"), "2"),
                                                (panel.save_button, "3")],
          crop=QRect(d.left(), form.top() - 4, d.width(), rect_in(panel.status, win).bottom() - form.top() + 12), pad=30)
    panel.save()
    yield saved(panel, "走水")
    scroll_to(interests, panel.status)
    yield 600
    s = rect_in(panel.status, win)
    shoot(path("area-16-new-saved"), win, marks=[(panel.status, "1")], crop=QRect(d.left(), s.top() - 8, d.width(), s.height() + 16), pad=30)
    log("new: " + panel.status.text())
    # 7. 使わなくなった地域: 有効を外す.
    panel.form_tabs.setCurrentIndex(1)
    scroll_to(interests, panel.status)
    yield 300
    panel.active.setChecked(False)
    yield 500
    form = rect_in(panel.form, win)
    shoot(path("area-17-inactive"), win, marks=[(with_label(panel.active, win, "有効"), "1"), (panel.save_button, "2")],
          crop=QRect(d.left(), form.top() - 4, d.width(), form.height() + 8), pad=30)
    panel.save()
    yield saved(panel, "走水")
    yield 600
    panel.form_tabs.setCurrentIndex(0)
    # 8. 一括編集: 長浦港 and 横須賀本港.
    honko = next(a for a in panel.book.areas if a.name == "横須賀本港")
    panel.tree.clearSelection()
    for key in (honko.key, nagaura.key):
        panel._items[key].setSelected(True)
    scroll_to(interests, panel.tree)
    yield 800
    rows = union(*[tree_row(panel.tree, panel._items[k], win) for k in (honko.key, nagaura.key)])
    t = rect_in(panel.tree, win)
    shoot(path("area-18-bulk-choose"), win, marks=[(rows, "1"), (panel.buttons["bulk"], "2")],
          crop=QRect(d.left(), t.top() - 4, d.width(), rect_in(panel.buttons["bulk"], win).bottom() - t.top() + 12), pad=30)
    panel.open_bulk()
    yield lambda: panel.bulk_dialog is not None and panel.bulk_dialog.isVisible()
    bulk = panel.bulk_dialog
    bulk.tick("ownerGroup", "第1班")
    bulk.tick("note", ("2026-12 見直し", True))
    from qgis.PyQt.QtGui import QIcon
    for b in bulk.buttons.buttons():
        b.setIcon(QIcon())
    yield 600
    ok = bulk.buttons.button(QDialogButtonBox.StandardButton.Ok)
    shoot(path("area-19-bulk"), bulk, marks=[(union(rect_in(bulk.ticks["ownerGroup"], bulk), rect_in(bulk.inputs["ownerGroup"], bulk)), "1"),
                                             (union(rect_in(bulk.ticks["note"], bulk), rect_in(bulk.inputs["note"], bulk)), "2"), (ok, "3")])
    later(ok.click)
    yield lambda: isinstance(modal(), QMessageBox)
    yield 600
    box = modal()
    go = go_button(box)
    shoot(path("area-20-bulk-confirm"), box, marks=[(go, "1")])
    go.click()
    yield lambda: modal() is None
    yield lambda: not panel._bulk_running and not panel._rules_running and panel.bulk_undo_button.isVisible()
    scroll_to(interests, panel.status)
    yield 800
    s = union(rect_in(panel.status, win), rect_in(panel.bulk_undo_button, win))
    shoot(path("area-21-bulk-done"), win, marks=[(panel.status, "1"), (panel.bulk_undo_button, "2", "top")],
          crop=QRect(d.left(), s.top() - 30, d.width(), s.height() + 38), pad=30)
    log("bulk: " + panel.status.text())
    # 9. 取り込み: the file (長浦港 by 管理番号, 猿島 new, 走水 by name only).
    source = write_import_file()
    panel.open_import()
    yield lambda: panel.import_dialog is not None and panel.import_dialog.isVisible()
    dialog = panel.import_dialog
    dialog.resize(900, 760)
    dialog.move(win.x() + 120, win.y() + 20)
    dialog.choose_file(source)
    yield 800
    dialog.try_run()
    yield lambda: dialog.plan is not None
    yield 800
    shoot(path("area-22-import"), dialog, marks=[(dialog.file_label, "1"), (dialog.try_button, "2"), (dialog.table, "3")], width=WIDE)
    dialog.run_import(ask=False)
    yield lambda: not dialog._running and dialog.result is not None
    yield lambda: not panel._rules_running
    yield 1500
    close_follow(requests)
    shoot(path("area-23-import-done"), dialog, marks=[(dialog.status, "1", "top"), (dialog.undo_button, "2", "top")],
          crop=[dialog.status, dialog.undo_button], margin=(8, 34))
    log("import: " + dialog.status.text())
    dialog.close()
    yield 500
    # 10. 自分の関心地域から共有の地域に登録: an area of one's own first.
    interests.tabs.setCurrentIndex(0)
    yield lambda: interests.book.items is not None
    interests.buttons["area"].setChecked(True)
    interests._drawn([list(p) for p in MY_AREA])
    interests.name.setText("観音崎の沖")
    interests._form_edited()
    interests.save()
    yield lambda: not interests._saving and any(i.name == "観音崎の沖" for i in interests.book.items or [])
    yield 600
    mine = next(i for i in interests.book.items if i.name == "観音崎の沖")
    interests.choose(mine.id)
    scroll_to(interests, interests.table)
    yield 800
    tab = interests.tabs.tabBar()
    mine_top = rect_in(interests.tabs, win).top() - 32
    shoot(path("area-24-mine"), win, marks=[(moved(tab.tabRect(0), tab, win), "1", "top"),
                                            (table_row(interests.table, [i.id for i in interests.shown].index(mine.id), win), "2"), (interests.buttons["org"], "3")],
          crop=QRect(d.left(), mine_top, d.width(), rect_in(interests.buttons["org"], win).bottom() - mine_top + 10), pad=30)
    interests.to_org()
    yield lambda: panel.isVisible() and panel.draft is not None and panel.draft.oid is None
    scroll_to(interests, panel.status)
    yield 800
    form = rect_in(panel.form, win)
    shoot(path("area-25-mine-shared"), win, marks=[(QRect(form.left(), form.top(), form.width(), 24), "1"), (with_label(panel.name, win, "名前"), "2"),
                                                   (panel.save_button, "3")],
          crop=QRect(d.left(), form.top() - 4, d.width(), rect_in(panel.status, win).bottom() - form.top() + 10), pad=30)
    panel.cancel()
    yield 500
    # 12. 最新を取得.
    scroll_to(interests, panel.search)
    yield 300
    r = rect_in(panel.reload_button, win)
    shoot(path("area-26-reload"), win, marks=[(panel.reload_button, "1")], crop=QRect(d.left(), r.top() - 8, d.width(), r.height() + 16), pad=30)
    # 13. 保存できないとき: a 管理番号 another area has.
    sashimizu = next(a for a in panel.book.areas if a.name == "走水")
    panel.choose(sashimizu.key)
    yield lambda: panel.draft is not None and panel.draft.name == "走水"
    panel.form_tabs.setCurrentIndex(1)
    panel.area_id.setText("NA-000101")
    panel._form_edited()
    panel.save()
    scroll_to(interests, panel.status)
    yield 600
    form = rect_in(panel.form, win)
    shoot(path("area-27-problem"), win, marks=[(with_label(panel.area_id, win, "管理番号"), "1"), (panel.problem, "2")],
          crop=QRect(d.left(), form.top() - 4, d.width(), form.height() + 8), pad=30)
    log("problem: " + panel.problem.text())
    panel.cancel()
    panel.form_tabs.setCurrentIndex(0)
    yield 300


LEVELS = [{"name": "機密性2", "mark": "【機2】", "color": "#5b21b6", "note": "複製・転送は許可制"},
          {"name": "機密性3", "mark": "【機3】", "color": "#b91c1c", "note": "持出禁止"}]
KINDS = [{"name": "営業情報", "mark": "営業"}, {"name": "技術情報", "mark": "技術"}, "特許"]


def flow_level():
    """機密区分の表示 (#classification): the band and the status bar's mark over an image, and a record's own (the last: the levels stay)."""
    from mikage.core import classification
    from mikage.qgis_io.catalog_io import footprint
    from mikage.qgis_io.obs_images import CATALOG_URL, LEVEL
    from mikage.ui.level_marks import BAND_NAME, STATUS_NAME

    catalog = dock("SatObsImageCatalog")
    layout(left=[catalog], widths=(430,))
    canvas.setExtent(QgsRectangle(139.70, 35.25, 139.80, 35.35))
    canvas.refresh()
    yield 800
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("extent"))
    catalog.search()
    yield lambda: catalog.search_button.isEnabled() and catalog.model.rowCount() > 0
    newest = max(catalog.model.records, key=lambda r: r.attributes["ACQ_TIME"])
    catalog.table.selectRow(catalog.model.records.index(newest))
    catalog.open_records([newest])
    yield 4000
    canvas.setExtent(footprint(newest.geometry).boundingBox())
    canvas.refresh()
    plugin().context.config.classification = classification.classification_of(
        {"levels": LEVELS[:1], "categories": KINDS, "default": {"level": "機密性2", "categories": ["営業情報"]}, "qgisBar": True}, [])
    plugin().context.configChanged.emit()
    yield 2500
    quiet_bar()
    shoot(path("classification"), win, width=WIDE,
          marks=[(win.findChild(QWidget, BAND_NAME), "1", "bottom"), (win.findChild(QWidget, STATUS_NAME), "2", "top")])
    # 観測記録の機密区分 (#obs-level): the image's own level is above the tables'; the form's 詳細 has it (no band: as most workplaces see it).
    plugin().context.config.classification = classification.classification_of(
        {"levels": LEVELS, "categories": KINDS, "default": "機密性2"}, [])
    for layer in QgsProject.instance().mapLayers().values():
        if layer.customProperty(CATALOG_URL):
            layer.setCustomProperty(LEVEL, classification.join("機密性3", "技術情報"))
    plugin().context.configChanged.emit()
    obs = dock("SatObsObservations")
    layout(right=[obs], widths=(OBS_WIDTH,))
    if obs.store_select.findText("モック観測記録") >= 0:
        obs.store_select.setCurrentIndex(obs.store_select.findText("モック観測記録"))
    yield lambda: obs.book is not None and obs.book.loaded and obs.book.current is not None
    obs.images_part.refresh_images()
    ship = next(p for p in sample_images() if p["id"] == newest.id)["ships"][1]
    fit_right(canvas, ship["lon"] - 0.004, ship["lat"] - 0.004, ship["lon"] + 0.004, ship["lat"] + 0.004, strip=560, border=70)
    obs.modes_part.record_button.setChecked(True)
    yield lambda: obs.active
    yield 1500
    obs.map_input_part.map_clicked(ship["lon"], ship["lat"], None)
    yield lambda: obs.form_part.form.isVisible()
    obs.form_part.kind_input.setText("船舶 > 貨物船")
    obs.form_part.form_tabs.setCurrentWidget(obs.form_part.detail_page)
    yield lambda: obs.form_part.level_select.isVisible()
    yield 800
    scroll_to(obs, obs.form_part.submit_button)
    yield 500
    quiet_bar()
    shoot(path("obs-level"), win, width=WIDE, crop=window_part(win.width() - OBS_WIDTH - 560, win.width(), rect_in(canvas, win).top(), rect_in(obs, win).bottom()),
          marks=[(with_label(obs.form_part.level_select, win, "機密区分"), "1"), (with_label(obs.form_part.level_fields.checks, win, "情報の種類"), "2")])


def flow_trial():
    """入手時間の試算 (#delivery-trial): the window over a place of the sample, a picture that waits for the working hours chosen."""
    plan = dock("SatObsImagingPlan")
    layout(right=[plan], widths=(560,))
    yield 500
    plan.set_point(139.75, 35.30)
    yield lambda: plan.plan_task is None and plan.loaded
    dialog = plugin().open_delivery_trial()
    dialog.resize(1160, 700)
    yield lambda: dialog.task is None and dialog.run_button.isEnabled() and bool(dialog.shots)
    waits = [s for s in dialog.shots if s.delivery and any(leg.waited for leg in s.delivery.usual.legs)]
    dialog._choose(waits[0] if waits else None)
    yield 500
    boxes = dialog.flow_area.widget().findChildren(QCheckBox)
    shoot(path("delivery-trial"), dialog, width=900,
          marks=[(dialog.run_button, "1", "bottom"), (boxes[0], "2"), (dialog.table.horizontalHeader(), "3", "bottom"), (dialog.path, "4", "top")])
    dialog.close()


def whole_dock(d: QDockWidget) -> QImage:
    """The dock's title bar and all of its body (a dock's own picture has only what is scrolled to)."""
    scroll = d.widget()
    title = d.grab(QRect(0, 0, d.width(), scroll.geometry().top())).toImage()
    body = scroll.widget().grab().toImage()
    out = QImage(body.width(), title.height() + body.height(), QImage.Format.Format_RGB32)
    p = QPainter(out)
    # The right end of the title (its buttons) kept, the scroll bar's width of it left out before them.
    p.drawImage(0, 0, title)
    p.drawImage(body.width() - TITLE_END, 0, title.copy(title.width() - TITLE_END, 0, TITLE_END, title.height()))
    p.drawImage(0, title.height(), body)
    p.end()
    return out


#: The part of a dock's title bar with its two buttons.
TITLE_END = 44
#: The 観測記録 dock's width in the pictures of the whole of it.
SCREEN_DOCK = 480


def flow_screen():
    """観測記録ドックの並び (#obs-screen) and 画面の見た目 (020-first.html): the dock's tabs side by side, and the dock in 標準 and スマート."""
    from mikage.ui import theme

    catalog, obs = dock("SatObsImageCatalog"), dock("SatObsObservations")
    layout(left=[catalog], widths=(430,))
    canvas.setExtent(QgsRectangle(139.70, 35.25, 139.80, 35.35))
    canvas.refresh()
    yield 800
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("extent"))
    catalog.search()
    yield lambda: catalog.search_button.isEnabled() and catalog.model.rowCount() > 0
    newest = max(catalog.model.records, key=lambda r: r.attributes["ACQ_TIME"])
    catalog.table.selectRow(catalog.model.records.index(newest))
    catalog.open_records([newest])
    yield 4000
    layout(right=[obs], widths=(SCREEN_DOCK,))
    if obs.store_select.findText("モック観測記録") >= 0:
        obs.store_select.setCurrentIndex(obs.store_select.findText("モック観測記録"))
    yield lambda: obs.book is not None and obs.book.loaded and obs.book.current is not None
    ships = next(p for p in sample_images() if p["id"] == newest.id)["ships"]
    lons, lats = [s["lon"] for s in ships], [s["lat"] for s in ships]
    canvas.setExtent(QgsRectangle(min(lons) - 0.02, min(lats) - 0.02, max(lons) + 0.02, max(lats) + 0.02))
    canvas.refresh()
    obs.modes_part.record_button.setChecked(True)
    yield lambda: obs.active
    yield 1500
    ship = ships[1]
    obs.map_input_part.map_clicked(ship["lon"], ship["lat"], None)
    yield lambda: obs.form_part.form.isVisible()
    obs.form_part.choose_kind(["船舶"])
    obs.form_part.pick_activity("停泊")
    yield 800
    basic = obs.widget().widget().grab().toImage()
    looks = [("標準", whole_dock(obs))]
    theme.set_look(theme.SMART)
    yield 1200
    looks.append(("スマート", whole_dock(obs)))
    theme.set_look(theme.STANDARD)
    yield 800
    side_by_side(path("look-smart"), [[looks[0]], [looks[1]]])
    # 「詳細」 with the length and heading of two points; then 「管理」.
    obs.form_part.close_form()
    obs.modes_part.set_two_point(True)
    obs.map_input_part.map_clicked(ship["lon"] - 0.0003, ship["lat"] - 0.0004, None)
    obs.map_input_part.map_clicked(ship["lon"] + 0.0003, ship["lat"] + 0.0004, None)
    yield lambda: obs.form_part.form.isVisible()
    obs.form_part.form_tabs.setCurrentWidget(obs.form_part.detail_page)
    yield 800
    detail = obs.form_part.form.grab().toImage()
    obs.form_part.close_form()
    obs.modes_part.set_two_point(False)
    obs.tabs.setCurrentIndex(1)
    yield 800
    manage = without_blank_end(obs.tabs.grab().toImage())
    obs.tabs.setCurrentIndex(0)
    obs.modes_part.record_button.setChecked(False)
    side_by_side(path("obs-screen"), [[("タブ「記録」（新しい記録のフォームは「基本」）", basic)],
                                      [("フォームのタブ「詳細」（2 点で記録）", detail), ("タブ「管理」（設定は PC ごと）", manage)]])


SCENARIOS = {"obs": flow_obs, "request": flow_request, "plan": flow_plan, "check": flow_check, "layer": flow_layer, "areas": flow_areas,
             "screen": flow_screen, "trial": flow_trial, "level": flow_level}


def set_role(name: str) -> None:
    """The role (担当) ticked alone, as in 「担当と個人設定」: its menus and toolbar buttons (and the mock's table)."""
    from mikage.core import roles

    plugin().role_keeper.choose(roles.codes_of([name]))
    settle(5)


ROLES = {"obs": "観測記録の担当", "request": "撮像を依頼する人", "plan": "撮像計画の担当", "check": "撮像を依頼する人", "layer": "撮像を依頼する人",
         "areas": "観測記録の担当", "screen": "観測記録の担当", "trial": "撮像計画の担当", "level": "観測記録の担当"}


def add_basemap() -> None:
    background = os.environ.get("BASEMAP")
    if background and os.path.exists(background):
        layer = QgsRasterLayer(background, BASEMAP_NAME)
        QgsProject.instance().addMapLayer(layer, False)
        QgsProject.instance().layerTreeRoot().insertLayer(-1, layer)


def everything():
    win.move(0, 0)
    # The sample 関心地域・地点 layers (added at start) are not part of these steps.
    for layer in list(QgsProject.instance().mapLayers().values()):
        if layer.name() in ("関心地域", "関心地点"):
            QgsProject.instance().removeMapLayer(layer.id())
    add_basemap()
    for name in FLOWS:
        log(f"--- {name}")
        # A window left open by the flow before (it would show over the docks in the screen pictures).
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible():
                log(f"closed: {w.windowTitle()}")
                w.close()
        win.resize(*WINDOW[name])
        settle(10)
        set_role(ROLES[name])
        log("toolbar: " + "・".join(a.text() for a in plugin().toolbar.actions()) if hasattr(plugin(), "toolbar") else "")
        yield from SCENARIOS[name]()
        yield 300


def finished():
    log("done")
    LOG.close()
    # Without 「保存しますか」 for the project changed on the way.
    later(lambda: os._exit(0), 300)


#: Kept here: Qt holds the runner's bound methods weakly.
RUNNER = Runner(everything(), log, finished)
# The plugin reads its settings file and preloads after QGIS starts.
later(RUNNER.start, 5000)
