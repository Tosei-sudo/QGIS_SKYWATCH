"""
Active learning in the dock 「AI 結果」: the results the AI is least sure of
come first (要確認); 「誤検出」 records a checked area around the result
(nothing there), 「正」 records it as an observation, each going to the next
one to look at; deleting the area takes a rejection back; training reads a
rejection as a window of background around it; 「確認結果で追加学習」 opens
the training on the image and the trained model that found the results.
"""
import sys
import types

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle  # noqa: E402

from mikage.core.ai.review import is_rejection  # noqa: E402
from mikage.core.obs.ai_origin import AiOrigin  # noqa: E402
from mikage.core.obs.areas import ObsArea  # noqa: E402
from mikage.core.obs.flows import living  # noqa: E402
from mikage.core.obs.model import Observation, default_taxonomy  # noqa: E402
from mikage.qgis_io.prefs import ai as ai_prefs  # noqa: E402
from mikage.qgis_io.ai_io import Grid  # noqa: E402
from mikage.qgis_io.train_io import area_geometries, labels_from_book, windows_of  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_detection_results import (  # noqa: E402,F401 (the fixture)
    WGS84, detection_layer, open_image, plugin, ship_box,
)


def found(view):
    return [(r.score, view.list.topLevelItem(i).text(7), view.list.topLevelItem(i).text(0)) for i, (_s, r) in enumerate(view.feed.rows)]


def test_the_least_sure_first_and_the_judgements_kept(plugin, monkeypatch):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    view = p.docks["SatObsAiResults"]
    book = p.api.observation_dock.book
    image = open_image(tmp_path, "d1", "2026-10-01T01:00:00Z")
    iface.setActiveLayer(image)
    dock.set_review_first(True)
    assert dock.sure == 0.8
    layer = detection_layer("d1.tif", [("boat", 0.9, ship_box(139.70, 35.60)), ("boat", 0.3, ship_box(139.65, 35.62)),
                                       ("boat", 0.6, ship_box(139.66, 35.63)), ("boat", 0.85, ship_box(139.67, 35.64))])
    QgsProject.instance().addMapLayer(layer)
    assert wait_for(lambda: len(dock.rows) == 4)
    assert found(view) == [(0.3, "要確認", ""), (0.6, "要確認", ""), (0.85, "", ""), (0.9, "", "")]
    assert "要確認 2 件" in dock.status
    # Choosing in the list still chooses the feature it is.
    assert dock.next_to_review() == 0 and layer.selectedFeatureIds() == [2]

    dock.reject_rows([0], then=dock.next_to_review)
    [area] = [a for a in book.areas if a.deleted_at is None]
    # The wrong result in the area's AI columns (SOURCE 「AI誤検出」), the note left to the person (2026-11-27).
    assert is_rejection(area) and area.note == "" and area.unseen == "" and area.image_id == "d1.tif"
    assert (area.ai.source, area.ai.layer, area.ai.result_id, area.ai.score, area.ai.model) == ("AI誤検出", layer.name(), "2", 0.3, "港湾モデル")
    assert area.ai.detected_at is not None
    ring = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in area.ring]])
    wrong = ship_box(139.65, 35.62)
    wrong.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:3857"), WGS84, QgsProject.instance()))
    assert ring.contains(wrong) and ring.area() < wrong.area() * 5
    assert found(view)[0] == (0.3, "", "誤") and dock.selected_rows() == [1]
    assert "要確認 1 件・誤検出 1 件" in dock.status
    # Not twice.
    assert dock.reject_rows([0]) == [] and len(book.areas) == 1

    [o] = dock.accept_rows([1])
    assert o.kind == "船舶" and len(living(book.records)) == 1
    assert found(view)[1] == (0.6, "", "済")
    assert dock.selected_rows() == [] and dock.next_to_review() is None and dock.status.startswith("要確認の結果なし")

    # Read again: the judgements are the book's; the decided go last.
    dock.load("d1.tif", again=True)
    assert found(view) == [(0.85, "", ""), (0.9, "", ""), (0.6, "", "済"), (0.3, "", "誤")]
    dock.set_sure(1.01)
    assert [s for s, *_ in found(view)] == [0.85, 0.9, 0.6, 0.3] and found(view)[0][1] == "要確認"
    # Deleting the checked area takes the rejection back.
    book.remove_areas([area])
    dock.show_results()
    assert found(view)[0] == (0.3, "要確認", "")
    # Read as loaded, the list keeps its order.
    dock.set_review_first(False)
    assert [s for s, *_ in found(view)] == [0.9, 0.3, 0.6, 0.85]
    # 「未取り込みをすべて取り込み」 leaves the wrong one out (and asks first only when there are many).
    from mikage.ui import ai_results_dock

    assert dock.reject_rows([1])
    asked = []
    monkeypatch.setattr(ai_results_dock, "ask_no", lambda parent, title, text, **_k: asked.append(text) or False)
    monkeypatch.setattr(ai_results_dock, "ASK_OVER", 1)
    assert view.import_all() == [] and asked == ["未取り込み 2 件を観測記録に取り込み（誤検出は除外）"]
    assert dock.import_rows([1]) == [] and "誤検出" in dock.status
    saved = view.import_all(confirm=False)
    assert len(saved) == 2 and len(living(book.records)) == 3
    assert all(o.ai.score != 0.3 and o.note == "" for o in saved)


def test_training_opens_on_the_image_and_the_trained_model(plugin, monkeypatch):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    view = p.docks["SatObsAiResults"]
    model = tmp_path / "harbour2.onnx"
    model.write_bytes(b"onnx")
    ai_prefs.remember_trained_model("harbour2", str(model))
    image = open_image(tmp_path, "d1", "2026-10-01T01:00:00Z")
    QgsProject.instance().addMapLayer(detection_layer("d1.tif", [("boat", 0.4, ship_box(139.70, 35.60))], model="学習済み: harbour2"))
    assert wait_for(lambda: len(dock.rows) == 1)
    assert dock.training_inputs() == {"SOURCE": 0, "IMAGES": [image.id()], "BASE_MODEL": str(model)}
    opened = []
    # QGIS's processing module (only in the application): its dialog.
    fake = types.ModuleType("processing")
    fake.execAlgorithmDialog = lambda name, inputs: opened.append((name, inputs))
    monkeypatch.setitem(sys.modules, "processing", fake)
    view.train_button.click()
    assert opened == [("mikage:train_detector", dock.training_inputs())]


def test_a_rejection_is_a_window_of_background_in_training():
    ring = [[139.0, 35.0], [139.001, 35.0], [139.001, 35.001], [139.0, 35.001], [139.0, 35.0]]
    areas = [ObsArea("a1", "img", "img", None, ring, "", 0, 0, ai=AiOrigin("AI誤検出", "検出", "2", 0.3))]
    record = Observation("r1", "img", "img", None, "o1", "", "船舶", "", True, "", 139.0005, 35.0105, 0, 0, length=20.0)
    gathered = labels_from_book([record], areas, default_taxonomy())
    # The image looked over as a whole (its record of the class trained), and the wrong result.
    assert [(a.hard, a.geometry is None) for a in gathered.areas] == [(False, True), (True, False)]
    grid = Grid(139.0, 35.02, 0.0001, 0.0001, 200, 300)
    hard = area_geometries(gathered.areas, grid, WGS84, QgsProject.instance().transformContext(), "img", hard=True)
    others = area_geometries(gathered.areas, grid, WGS84, QgsProject.instance().transformContext(), "img", hard=False)
    assert len(hard) == 1 and len(others) == 1
    centre = hard[0].boundingBox().center()
    assert abs(centre.x() - 5) < 1 and abs(centre.y() - 195) < 1

    def read(extent: QgsRectangle, w, h):
        return np.full((h, w, 4), 255, np.uint8)

    boxes = np.array([[5.0, 95.0, 4.0, 4.0, 0]], np.float32)
    part = windows_of(read, grid, boxes, others, 32, np.random.default_rng(0), "img", hard=hard)
    assert part.hard == 1
    w = part.windows[-1]
    # The window is around the wrong result, and holds no object.
    assert len(w.boxes) == 0
