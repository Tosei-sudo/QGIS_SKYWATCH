"""
AI 学習（物体検出） by a trainer another plugin brings (qgis_io/outside_trainers.py): found when the tool is
opened, given the records' rectangles as they are turned and the background as files, and its ONNX file given
the classes' names and the history. The trainer here trains nothing: it looks at what it was given and answers
with a model of the tool's own.
"""
import json
import os
import types

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

import qgis.utils  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication, QgsCoordinateReferenceSystem, QgsProcessingContext, QgsProcessingException, QgsProcessingFeedback, QgsProject, QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QImage  # noqa: E402

from mikage.core.ai.api import InputSpec, new_model, read_meta  # noqa: E402
from mikage.core.obs.ai_origin import AiOrigin  # noqa: E402
from mikage.core.obs.areas import ObsArea  # noqa: E402
from mikage.core.obs.model import Observation, default_taxonomy  # noqa: E402
from mikage.processing_provider import train_algorithm  # noqa: E402
from mikage.qgis_io import qsettings  # noqa: E402
from mikage.qgis_io.outside_trainers import trainers  # noqa: E402
from mikage.qgis_io.prefs.ai import trained_models  # noqa: E402

SIZE = 1400
X0, Y0 = 380000, 3950000


class Trainer:
    """A trainer that only looks at what it is given."""
    api, key, label, tiles = 1, "fake26", "見本のネットワーク（回転矩形）", (640, 1024)
    why = ""
    error = None
    answer = {"epochs": 3, "stopped": False, "best": {"map50": 0.8123, "map": 0.5, "epoch": 2}, "seconds": 1.0, "loss": 1.25, "device": "cpu", "lr": 4e-4}

    def __init__(self):
        self.job = None
        self.files = {}

    def problem(self):
        return self.why

    def continues(self, onnx):
        return os.path.isfile(os.path.splitext(onnx)[0] + ".pt")

    def train(self, job, progress, log, cancelled):
        self.job = job
        for part in ("train", "val"):
            names = sorted(os.listdir(os.path.join(job["folder"], "images", part)))
            self.files[part] = []
            for name in names:
                with open(os.path.join(job["folder"], "labels", part, name.replace(".png", ".txt")), encoding="ascii") as f:
                    rows = np.array([line.split() for line in f.read().splitlines()], float).reshape(-1, 9)
                self.files[part].append((QImage(os.path.join(job["folder"], "images", part, name)), rows))
        if self.error:
            raise RuntimeError(self.error)
        progress("学習中… エポック 1 / 3", 0.5)
        log("見本のログ")
        with open(job["out"], "wb") as f:
            f.write(new_model([f"c{i}" for i in range(job["classes"])], InputSpec(), 256, "small").onnx())
        return dict(self.answer)


class Feedback(QgsProcessingFeedback):
    def __init__(self):
        super().__init__()
        self.lines = []
        self.error = ""

    def pushInfo(self, text):  # noqa: N802
        self.lines.append(text)

    def pushWarning(self, text):  # noqa: N802
        self.lines.append("警告 " + text)

    def reportError(self, text, fatal=False):  # noqa: N802
        self.error = self.error or text


@pytest.fixture
def trainer():
    t = Trainer()
    qgis.utils.plugins["fake_for_ai"] = types.SimpleNamespace(mikage_trainers=lambda: [t])
    yield t
    del qgis.utils.plugins["fake_for_ai"]


@pytest.fixture
def provider():
    from mikage.processing_provider.provider import SatObsProvider

    p = SatObsProvider()
    QgsApplication.processingRegistry().addProvider(p)
    yield p
    train_algorithm.set_book(lambda: None)
    qsettings.set_pref("trained_models", "[]")
    QgsApplication.processingRegistry().removeProvider(p)
    QgsProject.instance().removeAllMapLayers()


def image(path):
    from osgeo import gdal, osr

    ds = gdal.GetDriverByName("GTiff").Create(str(path), SIZE, SIZE, 3, gdal.GDT_Byte)
    ds.SetGeoTransform([X0, 1, 0, Y0, 0, -1])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    for b in range(3):
        ds.GetRasterBand(b + 1).WriteArray(np.full((SIZE, SIZE), 60 + 20 * b, np.uint8))
    ds = None
    layer = QgsRasterLayer(str(path), "A")
    QgsProject.instance().addMapLayer(layer)
    return layer


def labels(tmp_path, rows):
    """Polygons (class, centre x, centre y, length, width, degrees clockwise from north) in the image's pixels."""
    layer = QgsVectorLayer("Polygon?crs=EPSG:32654&field=class:string", "labels", "memory")
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY

    for cls, x, y, length, width, heading in rows:
        a = np.radians(heading)
        u, v = np.array([np.sin(a), np.cos(a)]) * length / 2, np.array([np.cos(a), -np.sin(a)]) * width / 2
        c = np.array([X0 + x, Y0 - y])
        f = QgsFeature(layer.fields())
        f.setGeometry(QgsGeometry.fromPolygonXY([[QgsPointXY(*p) for p in (c - u - v, c + u - v, c + u + v, c - u + v, c - u - v)]]))
        f.setAttributes([cls])
        layer.dataProvider().addFeature(f)
    QgsProject.instance().addMapLayer(layer)
    return layer


def run(params):
    alg = QgsApplication.processingRegistry().createAlgorithmById("mikage:train_detector")
    context = QgsProcessingContext()
    context.setProject(QgsProject.instance())
    feedback = Feedback()
    result, ok = alg.run(params, context, feedback, catchExceptions=False)
    if not ok:  # (refused before it began: told, not raised)
        raise QgsProcessingException(feedback.error)
    return result, context, feedback


SHIPS = [("船舶", 200 + 150 * (i % 7), 200 + 250 * (i // 7), 60, 16, 20 * i) for i in range(28)]


def params(layer, tmp_path, **more):
    return {"IMAGES": [layer.id()], "SOURCE": 1, "CLASS_FIELD": "class", "NETWORK": 2, "EPOCHS": 3, "OUTPUT": str(tmp_path / "ships.onnx"), **more}


def test_without_the_plugin_the_tool_is_as_it_was(provider):
    alg = QgsApplication.processingRegistry().createAlgorithmById("mikage:train_detector")
    assert trainers() == []
    assert len(alg.parameterDefinition("NETWORK").options()) == 2
    assert alg.parameterDefinition("TILE").options() == ["128", "256", "384", "512"]


def test_with_it_its_network_and_sizes_come_after_the_tools_own(provider, trainer):
    alg = QgsApplication.processingRegistry().createAlgorithmById("mikage:train_detector")
    assert alg.parameterDefinition("NETWORK").options()[2:] == [trainer.label]
    assert alg.parameterDefinition("TILE").options() == ["128", "256", "384", "512", "640", "1024"]


def test_a_broken_plugin_or_another_version_is_left_out(trainer):
    def broken():
        raise RuntimeError("no")

    qgis.utils.plugins["broken"] = types.SimpleNamespace(mikage_trainers=broken)
    old = Trainer()
    old.api = 99
    qgis.utils.plugins["other"] = types.SimpleNamespace(mikage_trainers=lambda: [old])
    try:
        assert trainers() == [trainer]
    finally:
        del qgis.utils.plugins["broken"], qgis.utils.plugins["other"]


def test_trained_on_turned_rectangles_and_the_model_named(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    result, context, feedback = run(params(layer, tmp_path, LABELS=labels(tmp_path, SHIPS).id(), BOXES="memory:", TICKET=""))
    job = trainer.job
    assert (job["tile"], job["size"], job["classes"], job["epochs"], job["lr"], job["base"]) == (640, "small", 1, 3, 0, "")
    assert any("入力の大きさ: 256 → 640 画素" in line for line in feedback.lines) and "見本のログ" in feedback.lines
    everything = trainer.files["train"] + trainer.files["val"]
    assert trainer.files["train"] and all(i.width() == i.height() == 640 for i, _ in everything)
    # The rectangles are as turned as the labels: 60 × 16 pixels wherever a ship is whole.
    sides = []
    for _, rows in everything:
        for row in rows:
            ring = row[1:].reshape(4, 2) * 640
            sides.append(tuple(sorted((np.hypot(*(ring[1] - ring[0])), np.hypot(*(ring[2] - ring[1]))))))
    whole = [s for s in sides if abs(s[0] - 16) < 0.1 and abs(s[1] - 60) < 0.1]
    assert len(whole) >= len(SHIPS)
    # What MIKAGE writes into the model: the names, the input and the history.
    with open(result["OUTPUT"], "rb") as f:
        meta = read_meta(f.read())
    state = json.loads(meta["satobs"])
    assert meta["names"] == '{0: "船舶"}' and meta["imgsz"] == "[640, 640]"
    assert state["arch"] == {"name": "fake26", "size": "small"} and state["outside"] == trainer.label and state["classes"] == ["船舶"]
    [entry] = state["history"]
    assert entry["check"] == {"mAP50": 0.812, "mAP50-95": 0.5} and entry["objects"] == {"船舶": len(SHIPS)} and entry["images"] == ["A"]
    assert entry["options"] == {"tile": 640, "batch": 8, "lr": 4e-4, "device": "cpu"} and entry["loss"] == 1.25
    assert trained_models()[0][1] == result["OUTPUT"]
    boxes = context.getMapLayer(result["BOXES"])
    assert boxes.featureCount() == len(SHIPS)
    assert {round(f.geometry().area()) for f in boxes.getFeatures()} == {60 * 16}
    assert not os.path.exists(job["folder"])


def test_records_with_their_background_and_wrong_results(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    from qgis.core import QgsCoordinateTransform, QgsPointXY

    to = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32654"), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())

    def lonlat(x, y):
        p = to.transform(QgsPointXY(X0 + x, Y0 - y))
        return p.x(), p.y()

    def record(i, x, y, **more):
        lon, lat = lonlat(x, y)
        return Observation(f"r{i}", "a.tif", "a.tif", None, f"o{i}", "", "船舶 > 支援船", "", True, "", lon, lat, 0, 0, length=60.0, heading=30.0, width=16.0, **more)

    wrong = [lonlat(x, y) for x, y in ((1180, 1180), (1220, 1180), (1220, 1220), (1180, 1220))]
    book = types.SimpleNamespace(
        label="見本", taxonomy=default_taxonomy,
        records=[record(0, 320, 320), record(1, 500, 320, ai=AiOrigin("AI", continuation="点検で自動継続"))],
        areas=[ObsArea("w", "a.tif", "a.tif", None, wrong, "", 0, 0, ai=AiOrigin("AI誤検出", "検出", "7", 0.4))])
    train_algorithm.set_book(lambda: book)
    _, _, feedback = run(params(layer, tmp_path, SOURCE=0, DEPTH=1, VALIDATION=0))
    images = trainer.files["train"]
    assert not trainer.files["val"]
    labelled = [(i, rows) for i, rows in images if len(rows)]
    assert labelled and any("誤検出として確認した 1 件" in line for line in feedback.lines)
    first, rows = labelled[0]
    ring = rows[0][1:].reshape(4, 2) * 640
    long = max((ring[1] - ring[0], ring[2] - ring[1]), key=lambda e: np.hypot(*e))
    assert np.hypot(*long) == pytest.approx(60, abs=1)
    assert np.degrees(np.arctan2(long[0], -long[1])) % 180 == pytest.approx(30, abs=1.5)
    # The AI's word alone: neither a label nor background, the grey of no data.
    assert sum(len(rows) for _, rows in images) == len(labelled)
    assert first.pixelColor(500, 320).getRgb()[:3] == (114, 114, 114) and first.pixelColor(320, 320).getRgb()[:3] == (60, 80, 100)


def test_trained_further_the_old_classes_come_first(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    base, _, _ = run(params(layer, tmp_path, LABELS=labels(tmp_path, SHIPS).id(), TILE=5, SIZE=1))
    assert trainer.job["tile"] == 1024 and trainer.job["size"] == "medium"
    more = labels(tmp_path, SHIPS + [("航空機", 700, 100, 40, 40, 0)])
    further = {"LABELS": more.id(), "BASE_MODEL": base["OUTPUT"], "NETWORK": 0, "OUTPUT": str(tmp_path / "more.onnx")}
    with pytest.raises(QgsProcessingException, match="元のモデルの隣になし（学習時に保存された ships.pt）"):
        run(params(layer, tmp_path, **further))
    (tmp_path / "ships.pt").write_bytes(b"")
    result, _, feedback = run(params(layer, tmp_path, **further))
    # By the model's own trainer, whatever the network chosen, with its size and input.
    assert (trainer.job["base"], trainer.job["tile"], trainer.job["size"], trainer.job["classes"]) == (base["OUTPUT"], 1024, "medium", 2)
    with open(result["OUTPUT"], "rb") as f:
        state = json.loads(read_meta(f.read())["satobs"])
    assert state["classes"] == ["船舶", "航空機"] and len(state["history"]) == 2
    assert state["history"][1]["base"] == "ships.onnx" and state["history"][1]["newClasses"] == ["航空機"]
    assert any("新しいクラス 航空機" in line for line in feedback.lines)


def test_what_it_cannot_do_is_said_before_anything_is_read(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    given = params(layer, tmp_path, LABELS=labels(tmp_path, SHIPS).id())
    with pytest.raises(QgsProcessingException, match="表示と同じ（RGB）画像のみ"):
        run({**given, "BANDS": "1,2"})
    own = tmp_path / "own.onnx"
    own.write_bytes(new_model(["船舶"], InputSpec(), 256, "small").onnx())
    with pytest.raises(QgsProcessingException, match="で学習したものではない"):
        run({**given, "BASE_MODEL": str(own)})
    trainer.why = "同梱の部品がない"
    with pytest.raises(QgsProcessingException, match="使用不可: 同梱の部品がない"):
        run(given)
    assert trainer.job is None


def test_a_failed_training_leaves_its_log_but_not_the_images(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    trainer.error = "学習のプロセスが途中で終了（終了コード 1）"
    with pytest.raises(QgsProcessingException, match="学習に失敗: 学習のプロセスが途中で終了"):
        run(params(layer, tmp_path, LABELS=labels(tmp_path, SHIPS).id()))
    folder = trainer.job["folder"]
    assert os.path.isdir(folder) and not os.path.exists(os.path.join(folder, "images"))
    os.rmdir(folder)


def test_stopped_early_it_keeps_what_was_learnt(provider, trainer, tmp_path):
    layer = image(tmp_path / "a.tif")
    given = params(layer, tmp_path, LABELS=labels(tmp_path, SHIPS).id())
    trainer.answer = {"epochs": 1, "stopped": True, "best": None}
    result, _, feedback = run(given)
    assert os.path.isfile(result["OUTPUT"]) and any("中止。エポック 1 までの学習結果を保存" in line for line in feedback.lines)
    trainer.answer = {"epochs": 0, "stopped": True, "best": None}
    assert run(given)[0] == {}
