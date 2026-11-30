"""
立体の編集 (ui/building_3d_window.py, ui/building_view.py; tsudo 2026-11-30
「じゃおすすめで」 and the card 「別ウィンドウ＋読むタブ」): the 「建物」 dock's
tab 「立体」 shows the chosen building's 3D and where it came from; those who
edit open the window from there, take the shape's handles (the ridge, the
doors) or type its numbers, and save the ledger, its changes, the openings
and the 3D; a 3D made in ArcGIS Pro is asked about, a server that takes no
3D keeps the numbers and says why, 「影から高さ」's last height fills the
ridge, and the window follows the building chosen in the dock (asking about
changes not saved).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QEvent, QPointF, Qt  # noqa: E402
from qgis.PyQt.QtGui import QMouseEvent  # noqa: E402

from mikage.core import building_3d as b3  # noqa: E402
from mikage.core import buildings as bl  # noqa: E402
from mikage.tests.building_fakes import REST  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_buildings_dock import idle, ledger_row, open_dock, plugin, rows  # noqa: E402,F401
from mikage.ui import building_3d_window as window_module  # noqa: E402


def opened(dock, bid):
    dock.choose(bid)
    idle(dock)
    w = dock.open_shape()
    assert w is not None
    assert wait_for(lambda: w.model is not None and w.model.building.id == bid and not w.loading, 15000), w.status.text()
    w.resize(900, 600)
    w.view.resize(560, 480)
    return w


def saved(w):
    assert wait_for(lambda: w.task is None, 15000), w.result.text()
    return w.result.text()


def mouse(view, kind, x, y, button=Qt.MouseButton.LeftButton):
    types = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease}
    held = Qt.MouseButton.NoButton if kind == "release" else button
    event = QMouseEvent(types[kind], QPointF(x, y), button if kind != "move" else Qt.MouseButton.NoButton, held,
                        Qt.KeyboardModifier.NoModifier)
    {"press": view.mousePressEvent, "move": view.mouseMoveEvent, "release": view.mouseReleaseEvent}[kind](event)


def handle(view, key):
    view.grab()  # drawn: the handles placed
    return next(h for h in view.handles if h["key"] == key)


def test_the_tab_shows_the_3d_and_where_it_came_from(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    dock.choose("BLD-0001")
    idle(dock)
    assert dock.lower_tabs.isTabVisible(dock.shape_tab)
    text = dock.shape_facts.text()
    assert "形のもと: 数値から（屋根の形と高さ）・LOD 3" in text and "屋根: 切妻" in text and "高さ: 10 m（軒 9 m）" in text, text
    assert "口: 1 件" in text
    assert dock.shape_view.faces and not dock.shape_view.editable
    # The hangar: its 3D made elsewhere, its roof moved to the ledger's height.
    dock.choose("BLD-0003")
    idle(dock)
    text = dock.shape_facts.text()
    assert "形のもと: 3D の表（モック）・LOD 3" in text, text
    top = max(pt[2] for f in dock.shape_view.faces for ring in f["rings"] for pt in ring)
    assert top == pytest.approx(15.0, abs=0.05)
    # Those who do not edit: the tab without its button.
    assert not dock.shape_button.isHidden()
    dock.set_allows(lambda feature: feature != bl.EDIT)
    dock.roles_changed()
    assert dock.shape_button.isHidden()
    assert dock.open_shape() is None and "計画" in dock.status.text()


def test_the_handles_and_the_numbers_change_the_shape_and_saving_writes_four_tables(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    w = opened(dock, "BLD-0001")
    assert w.isVisible() and w.windowTitle().startswith("立体の編集 — 倉庫（サンプル）")
    assert w.roof_buttons["gabled"].isChecked() and (w.ridge.value(), w.eave.value(), w.levels.value()) == (10.0, 9.0, 2)
    assert w.direction.value() == -1 and "自動（90°）" in w.direction.specialValueText()
    assert w.table.rowCount() == 1 and w.table.cellWidget(0, 0).currentText() == "軒下"
    assert not w.banner.isVisible() and "LOD 3" in w.status.text()
    # The ridge's handle dragged up: the number follows.
    h = handle(w.view, "ridge")
    x, y = h["s"][0], h["s"][1]
    mouse(w.view, "press", x, y)
    mouse(w.view, "move", x, y - 40)
    mouse(w.view, "release", x, y - 40)
    assert w.model.height > 10.5 and w.ridge.value() == pytest.approx(w.model.height)
    assert "変更: 棟の高さ" in w.status.text()
    # The door's square moved along its wall.
    door = handle(w.view, "o-move")
    t0 = w.model.openings[0].t
    mouse(w.view, "press", door["s"][0], door["s"][1])
    mouse(w.view, "move", door["s"][0] + 25, door["s"][1])
    mouse(w.view, "release", door["s"][0] + 25, door["s"][1])
    assert w.model.openings[0].t != pytest.approx(t0)
    # The numbers typed: a hipped roof, its ridge 13 m running north, a door added.
    w.roof_buttons["hipped"].click()
    assert w.model.roof == "hipped" and w.eave.isEnabled()
    w.ridge.setValue(13.0)
    w.direction.setValue(0)
    edge = w.view.facing_edge()
    w.add_button.click()
    assert w.table.rowCount() == 2 and w.model.openings[1].edge == edge
    w.table.cellWidget(1, 4).setCurrentText("閉")
    w.source.setText("図面")
    assert w.dirty()
    assert w.save()
    text = saved(w)
    assert "3D の表に書いた（LOD 3）" in text and "口 2 件を保存" in text, text
    row = ledger_row(fake, "BLD-0001")
    assert (row["ROOF_SHAPE"], row["HEIGHT_M"], row["ROOF_DIRECTION"]) == ("寄棟", 13.0, 0.0)
    assert {"HEIGHT_M", "ROOF_SHAPE", "ROOF_DIRECTION"} <= set(row["MANUAL_FIELDS"].split(","))
    changes = [r["attributes"] for r in rows(fake, 5) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert any(c["CHANGE_SOURCE"] == "図面" and c["FIELD_NAME"] == "ROOF_SHAPE" for c in changes)
    openings = [r["attributes"] for r in rows(fake, 0) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert sorted(o["OPEN_STATE"] for o in openings) == sorted(["開", "閉"])
    (three,) = [r["attributes"] for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert three["SOURCE"] == b3.MIKAGE_SOURCE and three["LOD"] == 3
    # Saved: nothing left to save, the dock shows it.
    assert not w.dirty() and "変えたところはない" not in w.result.text()
    idle(dock)
    assert dock.chosen().roof_shape == "寄棟" and "屋根: 寄棟（棟の向き 0°）" in dock.shape_facts.text()
    assert not w.save() and "変えたところはない" in w.result.text()
    # 元に戻す: the values as saved.
    w.ridge.setValue(20.0)
    w.revert()
    assert w.ridge.value() == 13.0 and not w.dirty()


def test_a_3d_made_in_pro_is_asked_about(plugin, monkeypatch):
    p, fake, iface = plugin
    dock = open_dock(p)
    w = opened(dock, "BLD-0003")
    assert w.banner.isVisible() and "モック" in w.banner.text()
    assert w.model.height == 15.0
    w.ridge.setValue(16.0)
    # 取消: nothing written.
    monkeypatch.setattr(w, "ask_replace", lambda: None)
    assert not w.save()
    assert ledger_row(fake, "BLD-0003")["HEIGHT_M"] == 15.0
    # 台帳の高さだけ保存: the ledger's height, its 3D kept.
    monkeypatch.setattr(w, "ask_replace", lambda: False)
    assert w.save()
    text = saved(w)
    assert "3D の表" not in text, text
    assert ledger_row(fake, "BLD-0003")["HEIGHT_M"] == 16.0 and not ledger_row(fake, "BLD-0003").get("ROOF_SHAPE")
    (three,) = [r["attributes"] for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0003"]
    assert three["SOURCE"] == "モック"
    # 置き換えて保存: the 3D from the numbers in its place.
    w.roof_buttons["gabled"].click()
    monkeypatch.setattr(w, "ask_replace", lambda: True)
    assert w.save()
    assert "3D の表に書いた" in saved(w)
    (three,) = [r["attributes"] for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0003"]
    assert three["SOURCE"] == b3.MIKAGE_SOURCE
    assert not w.banner.isVisible()


def test_a_server_that_takes_no_3d_keeps_the_numbers(plugin):
    p, fake, iface = plugin
    fake.layers[f"{REST}/3"].extra["capabilities"] = "Query"
    dock = open_dock(p)
    w = opened(dock, "BLD-0002")
    assert w.model.roof == "flat" and w.model.height == 12.0
    w.roof_buttons["skillion"].click()
    assert w.direction.isEnabled()
    assert w.save()
    text = saved(w)
    assert "3D の表には書かなかった" in text and "--from-ledger" in text, text
    assert ledger_row(fake, "BLD-0002")["ROOF_SHAPE"] == "片流れ"
    assert not [r for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0002"]


def test_the_shadow_height_fills_the_ridge(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)

    class Shadow:
        @staticmethod
        def last_height():
            return 14.26, "IMG_0001.tif"

    dock.shadow = lambda: Shadow()
    w = opened(dock, "BLD-0002")
    assert w.shadow_button.isVisibleTo(w) and "14.3 m" in w.shadow_button.text()
    w.shadow_button.click()
    assert w.ridge.value() == pytest.approx(14.3) and w.source.text() == "IMG_0001.tif（影の長さ）"
    assert w.save()
    saved(w)
    row = ledger_row(fake, "BLD-0002")
    assert (row["HEIGHT_M"], row["HEIGHT_SOURCE"]) == (14.3, b3.SHADOW_SOURCE)


def test_the_window_follows_the_building_chosen(plugin, monkeypatch):
    p, fake, iface = plugin
    dock = open_dock(p)
    w = opened(dock, "BLD-0001")
    w.ridge.setValue(11.0)
    # Changes not saved kept: the window stays on its building.
    monkeypatch.setattr(window_module, "ask_no", lambda *a, **k: False)
    dock.choose("BLD-0002")
    idle(dock)
    assert w.model.building.id == "BLD-0001" and w.model.height == 11.0
    # Thrown away: the one chosen.
    monkeypatch.setattr(window_module, "ask_no", lambda *a, **k: True)
    dock.choose("BLD-0003")
    idle(dock)
    assert wait_for(lambda: w.model is not None and w.model.building.id == "BLD-0003" and not w.loading, 15000)
    # Closed: it no longer follows, and reads the building again when opened.
    w.close()
    dock.choose("BLD-0001")
    idle(dock)
    assert not w.isVisible() and w.model is None
    assert opened(dock, "BLD-0001") is w and w.model.height == 10.0
