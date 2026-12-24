"""
Active learning in 観測記録: 「次の要確認へ」 goes to the result the AI is least
sure of (要確認); 「誤検出」 records a checked area around the result (nothing
there), 「記録」 records it as an observation, each going to the next one to
look at; deleting the area takes a rejection back; training reads a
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

from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle, QgsVectorLayer,
)

from mikage.core.ai.review import ACCEPTED, is_rejection, REJECTED_STATE, SURE, TO_REVIEW  # noqa: E402
from mikage.core.obs.ai_origin import AiOrigin  # noqa: E402
from mikage.core.obs.areas import ObsArea  # noqa: E402
from mikage.core.obs.flows import living  # noqa: E402
from mikage.core.obs.model import Observation, default_taxonomy  # noqa: E402
from mikage.qgis_io.prefs import ai as ai_prefs  # noqa: E402
from mikage.qgis_io.ai_io import Grid  # noqa: E402
from mikage.qgis_io.train_io import area_geometries, labels_from_book, labels_from_features, pixel_boxes, unsure_shapes, windows_of  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_detection_results import (  # noqa: E402,F401 (the fixture)
    WGS84, detection_layer, open_image, plugin, ship_box,
)
from mikage.tests.test_qgis_obs_ai import settled  # noqa: E402


def states(feed) -> list:
    """The results as read: their score and what became of them."""
    return [(r.score, feed.state(i)) for i, (_s, r) in enumerate(feed.rows)]


def test_the_least_sure_first_and_the_judgements_kept(plugin, monkeypatch):
    p, iface, tmp_path = plugin
    obs, feed = p.api.observation_dock, p.api.ai_results
    book = obs.book
    iface.mapCanvas().setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    image = open_image(tmp_path, "d1", "2026-10-01T01:00:00Z")
    iface.setActiveLayer(image)
    assert feed.sure == 0.8
    layer = detection_layer("d1.tif", [("boat", 0.9, ship_box(139.70, 35.60)), ("boat", 0.3, ship_box(139.65, 35.62)),
                                       ("boat", 0.6, ship_box(139.66, 35.63)), ("boat", 0.85, ship_box(139.67, 35.64)),
                                       ("boat", 0.7, ship_box(139.68, 35.65))])
    QgsProject.instance().addMapLayer(layer)
    assert wait_for(lambda: len(feed.rows) == 5 and settled(obs))
    assert states(feed) == [(0.9, SURE), (0.3, TO_REVIEW), (0.6, TO_REVIEW), (0.85, SURE), (0.7, TO_REVIEW)]
    assert "要確認 3 件" in feed.status

    def chosen() -> list:
        """The scores of the results whose rows are chosen in the list."""
        return [feed.rows[obs._ai_row(tag)][1].score for tag in obs._ai_chosen()]

    # The least sure one: its row, and the feature it is.
    assert obs.next_found() == 1 and chosen() == [0.3] and wait_for(lambda: layer.selectedFeatureIds() == [2])
    [area] = obs.reject_found(obs._ai_chosen())
    # The wrong result in the area's AI columns (SOURCE 「AI誤検出」), the note left to the person (2026-11-27).
    assert is_rejection(area) and area.note == "" and area.unseen == "" and area.image_id == "d1.tif"
    assert (area.ai.source, area.ai.layer, area.ai.result_id, area.ai.score, area.ai.model) == ("AI誤検出", layer.name(), "2", 0.3, "港湾モデル")
    assert area.ai.detected_at is not None
    ring = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in area.ring]])
    wrong = ship_box(139.65, 35.62)
    wrong.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:3857"), WGS84, QgsProject.instance()))
    assert ring.contains(wrong) and ring.area() < wrong.area() * 5
    # The next one to look at comes by itself.
    assert wait_for(lambda: chosen() == [0.6]) and feed.state(1) == REJECTED_STATE
    assert "要確認 2 件・誤検出 1 件" in feed.status
    # Not twice.
    assert feed.reject_rows([1]) == [] and len(book.areas) == 1

    # Looked at in the form, saved there: the next one as well.
    obs.open_found(obs._ai_chosen()[0])
    obs.submit()
    assert wait_for(lambda: chosen() == [0.7]) and feed.state(2) == ACCEPTED
    [o] = living(book.records)
    assert o.kind == "船舶" and o.ai.score == 0.6
    # One worked on beside it does not: the one looked at stays chosen until it is judged.
    assert len(obs.record_found([feed.rows[3][1].tag])) == 1
    APP.processEvents()
    assert feed.state(3) == ACCEPTED and obs._ai_looking[0] == feed.rows[4][1].tag
    # The last one: nothing left to look at.
    [last] = obs.record_found([feed.rows[4][1].tag])
    assert wait_for(lambda: obs.status.text() == "要確認の AI の結果なし") and obs._ai_looking is None
    obs.remove([last])

    # Read again: the judgements are the book's.
    feed.load("d1.tif", again=True)
    assert states(feed) == [(0.9, SURE), (0.3, REJECTED_STATE), (0.6, ACCEPTED), (0.85, ACCEPTED), (0.7, TO_REVIEW)]
    feed.set_sure(1.01)
    assert states(feed)[0] == (0.9, TO_REVIEW)
    # Deleting the checked area takes the rejection back.
    book.remove_areas([area])
    feed.show_results()
    assert states(feed)[1] == (0.3, TO_REVIEW)
    # 「新規を記録」 leaves the wrong one out (and asks first only when there are many).
    from mikage.ui.obs_dock import ai

    assert feed.reject_rows([1])
    obs.set_list_in_view(False)  # (all of the image, not only what the map is zoomed to)
    asked = []
    monkeypatch.setattr(ai, "ask_no", lambda parent, title, text, **_k: asked.append(text) or False)
    monkeypatch.setattr(ai, "ASK_OVER", 1)
    assert obs.record_new() == [] and asked == ["AI 新規 2 件を、新しい対象物として記録"]
    assert feed.import_rows([1]) == [] and "誤検出" in feed.status
    saved = obs.record_new(ask=False)
    assert sorted(o.ai.score for o in saved) == [0.7, 0.9] and len(living(book.records)) == 4


def test_training_opens_on_the_image_and_the_trained_model(plugin, monkeypatch):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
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
    obs = p.api.observation_dock
    obs.ai_menu.aboutToShow.emit()
    assert obs.ai_train_action.isVisible()
    obs.ai_train_action.trigger()
    assert opened == [("mikage:train_detector", dock.training_inputs())]


def test_what_the_ai_alone_says_is_neither_learned_nor_background():
    """点検で自動継続 (tsudo 2026-12-24): no label, and no data where it lies in every window (a model is not taught its own word)."""
    def record(i, lat, how=""):
        ai = AiOrigin("AI検出", "検出", str(i), 0.95, continuation=how) if how else None
        return Observation(f"r{i}", "img", "img", None, f"o{i}", "", "船舶", "", True, "", 139.0100, lat, 0, 0, length=300.0, width=60.0, heading=45.0, ai=ai)

    seen, unseen, by_hand = record(1, 35.010), record(2, 35.012, "点検で自動継続"), record(3, 35.004, "自動継続")
    gathered = labels_from_book([seen, unseen, by_hand], [], default_taxonomy())
    assert len(gathered.labels) == 2 and len(gathered.unsure) == 1 and list(gathered.skipped.values()) == [1]
    context = QgsProject.instance().transformContext()
    grid = Grid(139.0, 35.02, 0.0001, 0.0001, 200, 200)
    blank = unsure_shapes(gathered.unsure, grid, WGS84, context, "img")
    boxes = pixel_boxes(gathered.labels, grid, WGS84, context, ["船舶"], "img")
    areas = area_geometries(gathered.areas, grid, WGS84, context, "img")
    whole = np.full((400, 400, 4), 255, np.uint8)

    def read(extent: QgsRectangle, w, h):
        return whole[:h, :w]

    part = windows_of(read, grid, boxes, areas, 32, np.random.default_rng(0), "img", blank=blank)
    assert part.windows and (whole == 255).all()  # (what was read is not written on)
    # The window around the one seen: the other is beside it, blank at its place only (it is slanted: not its whole box).
    w = next(w for w in part.windows if len(w.boxes) and (w.pixels[..., -1] == 0).any())
    gone = w.pixels[..., -1] == 0
    assert (w.pixels[gone] == 0).all() and (w.pixels[~gone] == 255).all()
    ring = blank[0]
    assert 0.8 < sum((p.pixels[..., -1] == 0).sum() for p in [windows_of(read, grid, np.array([[100, 80, 4, 4, 0]], np.float32), [], 64,
                                                                         np.random.default_rng(0), blank=blank).windows[0]]) / polygon_area(ring) < 1.2
    # A layer of the records says so in its column.
    layer = QgsVectorLayer("Point?crs=EPSG:4326&field=kind:string&field=ai_continuation:string", "記録", "memory")
    for how in ("", "自動継続", "点検で自動継続"):
        f = QgsFeature(layer.fields())
        f.setAttributes(["船舶", how])
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.01, 35.01)))
        layer.dataProvider().addFeature(f)
    gathered = labels_from_features(layer.getFeatures(), layer.fields(), WGS84, context, "kind", default_taxonomy())
    assert len(gathered.labels) == 2 and len(gathered.unsure) == 1


def polygon_area(ring) -> float:
    x, y = ring[:, 0], ring[:, 1]
    return abs(float((x * np.roll(y, -1) - y * np.roll(x, -1)).sum())) / 2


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
