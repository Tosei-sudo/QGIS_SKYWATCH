"""
The 「衛星パス」 dock in QGIS (the viewer's satellite-track spec): the
imaging plan's satellites, a moment and a period, the list, the colours, the
layers, pasted TLEs.
"""

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402

from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.geometry import map_reach  # noqa: E402
from mikage.tests.qgis_fakes import map_crs, wait_for  # noqa: E402
from mikage.tests.test_plan import EPOCH, LINE1, LINE2  # noqa: E402
from mikage.tests.test_qgis_imaging_plan import plugin  # noqa: E402,F401


def drawn(dock, ms=30000):
    dock.draw()
    assert wait_for(lambda: dock.task is None, ms), dock.status.text()


def test_the_samples_at_a_moment_and_over_a_period(plugin):
    p, iface, tmp = plugin
    settings.set_config_source("")
    p.context.reload()
    dock = p.api.satellite_pass
    dock.show()
    # Two sample satellites (each with its modes): both chosen, each in its own colour.
    assert wait_for(lambda: len([l for l in dock.tree.items() if l.checked]) == 2)
    assert len(dock.colors) == 2 and len(set(dock.colors.values())) == 2
    dock.set_time(at=EPOCH + 3600000)
    assert wait_for(lambda: dock.task is None and dock.tracks), dock.status.text()
    assert "2 機の軌跡と撮像可能な範囲" in dock.status.text() and "前後 15 分" in dock.status.text()
    assert dock.model.rowCount() == 2
    row = [dock.model.item(0, c).text() for c in range(5)]
    assert row[0] == "サンプル光学衛星" and row[2].endswith(" km") and row[3] in ("北行", "南行") and row[4] == "20° 以下・左右"
    sar = [dock.model.item(1, c).text() for c in range(5)]
    assert sar[4] == "20〜45°・右"
    assert dock.overlay.extent() is not None
    dock.zoom_to(1)
    # Over a period: up to a week.
    dock.set_time(start=EPOCH, end=EPOCH + 10 * 86400000)
    assert wait_for(lambda: dock.task is None, 60000)
    assert "最長 7 日" in dock.status.text()
    assert dock.model.headerData(1, 1) == "開始時の位置"
    # Daylight: the optical satellite's reach only in the day.
    dock.set_time(start=EPOCH, end=EPOCH + 200 * 60000)
    assert wait_for(lambda: dock.task is None)
    night = sum(len(b.inner) for b in dock.tracks[0][0].bands)
    dock.daylight.setCurrentIndex(1)
    drawn(dock)
    assert sum(len(b.inner) for b in dock.tracks[0][0].bands) < night
    areas, lines = dock.add_layer()
    assert lines.featureCount() == 2 and areas.featureCount() == 2
    assert sorted(f["kind"] for f in lines.getFeatures()) == ["地上軌跡", "地上軌跡"]
    # Coloured per satellite, as drawn.
    assert sorted(c.value() for c in areas.renderer().categories()) == ["サンプルSAR衛星（ストリップマップ）", "サンプル光学衛星"]
    # Nothing chosen.
    dock.tree.check_all(False)
    drawn(dock)
    assert "表示する衛星を選択" in dock.status.text() and dock.model.rowCount() == 0
    assert not dock.layer_button.isEnabled()
    dock.hide()
    assert dock.overlay.extent() is None


def test_the_catalog_and_pasted_tles(plugin):
    p, iface, tmp = plugin
    dock = p.api.satellite_pass
    dock.show()
    # The imaging plan's catalog (two satellites with TLEs): as few, both start chosen.
    assert wait_for(lambda: len(dock.tree.items()) == 2, 30000), dock.status.text()
    assert all(l.checked for l in dock.tree.items())
    # A pasted satellite is added chosen; the others keep their choice.
    dock.tree.check_all(False)
    dock.tle.setPlainText(f"ISS\n{LINE1}\n{LINE2}")
    assert [l.sat.name for l in dock.tree.items() if l.checked] == ["ISS"]
    dock.set_time(at=EPOCH + 3600000)
    assert wait_for(lambda: dock.task is None and dock.tracks)
    assert [t.sat.name for t, _ in dock.tracks] == ["ISS"]
    assert QgsProject.instance().count() == 0


def test_the_screens_level_goes_up_to_the_satellites_shown(plugin, monkeypatch):
    """衛星ごとの機密区分 (2026-12-24)."""
    from mikage.core import classification
    from mikage.core.config import parse_config

    p, _iface, _tmp = plugin
    dock = p.api.satellite_pass
    dock.show()
    assert wait_for(lambda: len(dock.tree.items()) == 2 and dock.task is None and len(dock.tracks) == 2, 30000), dock.status.text()
    classification.use(parse_config({"classification": {"levels": ["低", {"name": "高", "mark": "高"}], "default": "低"}})[0].classification)
    try:
        for level, screen in (("高", "高"), ("", "低")):
            dock.tracks[0][0].sat.level = level
            dock._show(dock.tracks, "", None)
            assert classification.screen().name == screen
        dock.tracks[0][0].sat.level = "高"
        dock._show(dock.tracks, "", None)
        dock.hide()
        assert classification.screen().name == "低"
    finally:
        classification.watch(None)
        classification.use(None)


def _on_the_map(extent) -> bool:
    """A box (map units) the map can show: finite and this side of the pole (UTM's far side comes back past 10,000 km)."""
    import math

    values = (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())
    return all(math.isfinite(v) for v in values) and abs(extent.yMaximum()) < 1.2e7 and abs(extent.yMinimum()) < 1.2e7


def test_a_day_of_tracks_on_a_utm_map(plugin):
    # tsudo, 2026-12-03: 「投影法が UTM とかに変わってるとき撮像計画ドックからのレイヤーがエラーを出す場合がある」.
    p, iface, tmp = plugin
    settings.set_config_source("")
    p.context.reload()
    dock = p.api.satellite_pass
    with map_crs(iface, "EPSG:32654") as crs:
        dock.show()
        assert wait_for(lambda: len([l for l in dock.tree.items() if l.checked]) == 2)
        dock.ticks.setChecked(True)
        dock.set_time(start=EPOCH, end=EPOCH + 86400000)
        assert wait_for(lambda: dock.task is None and dock.tracks, 60000), dock.status.text()
        # Was 「衛星パスの計算: 結果の表示で失敗」 (QgsCsException: the tracks cross the equator 90° from 141°E), the status left
        # at 「計算中」. Now drawn, with what the map shows of them.
        assert "2 機の軌跡と撮像可能な範囲" in dock.status.text()
        assert "地図の投影法（WGS 84 / UTM zone 54N）で描画可能なのは中央の経線から ±75° まで" in dock.status.text()
        drawn = [b.asGeometry() for b in dock.overlay.bands if not b.asGeometry().isEmpty()]
        assert drawn and all(_on_the_map(g.boundingBox()) for g in drawn)
        from qgis.core import QgsRectangle
        from qgis.gui import QgsVertexMarker

        markers = [m.center() for m in dock.overlay.items if isinstance(m, QgsVertexMarker)]
        assert markers and all(_on_the_map(QgsRectangle(c, c)) for c in markers)
        dock.zoom_to()
        from mikage.qgis_io.geometry import map_point

        shown = iface.canvas.extent()
        assert shown.isFinite() and shown.contains(map_point(crs, 139.7, 35.7)) and abs(shown.center().y()) < 1e7
        # The layers: what the map shows of the tracks (the rest drawn as stripes across it, or not at all).
        reach = map_reach(crs)
        areas, lines = dock.add_layer()
        assert areas.featureCount() == 2 and lines.featureCount() == 2
        for layer in (areas, lines):
            assert all(reach.contains(part) for f in layer.getFeatures() for part in f.geometry().asGeometryCollection())


def test_the_tracks_follow_the_maps_crs(plugin):
    p, iface, tmp = plugin
    settings.set_config_source("")
    p.context.reload()
    dock = p.api.satellite_pass
    dock.show()
    assert wait_for(lambda: len([l for l in dock.tree.items() if l.checked]) == 2)
    dock.set_time(at=EPOCH + 3600000)
    assert wait_for(lambda: dock.task is None and dock.tracks), dock.status.text()
    from qgis.gui import QgsVertexMarker

    def satellites():
        return [m.center() for m in dock.overlay.items if isinstance(m, QgsVertexMarker)]

    assert satellites() and all(abs(c.x()) <= 180 for c in satellites())
    # The map turned to UTM (画像カタログ's 「投影法を画像に合わせる」): drawn again in it, not left in degrees.
    with map_crs(iface, "EPSG:32654"):
        assert all(abs(c.x()) > 1000 or abs(c.y()) > 1000 for c in satellites())
        assert all(_on_the_map(b.asGeometry().boundingBox()) for b in dock.overlay.bands if not b.asGeometry().isEmpty())
    assert all(abs(c.x()) <= 180 for c in satellites())
    dock.hide()
