"""
AI 検出の精度評価 (tsudo 2026-12-16) in QGIS: a detection layer against a
right-answer layer (polygons by IoU, in another CRS, its threshold, クラス整合,
by image, points), against the observation records of the detection layer's
images (outlines and points, records and detections left out, the plugin's
classes read as the records' kinds, a shared store asked in a task), the
layers and the report written, the judged layers' look, the dialog's first
choice.
"""
from dataclasses import replace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsGeometry,
    QgsPointXY, QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsRectangle, QgsVectorLayer,
)

from mikage.core.obs.ai_origin import AiOrigin  # noqa: E402
from mikage.core.obs.areas import ObsArea  # noqa: E402
from mikage.core.obs.model import Observation, default_taxonomy  # noqa: E402
from mikage.core.obs.taxonomy import Taxon  # noqa: E402

X0, Y0 = 380000, 3950000
UTM = QgsCoordinateReferenceSystem("EPSG:32654")
WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
DETECTION_FIELDS = "field=class:string&field=class_id:integer&field=score:double&field=image:string&field=image_id:string" \
                   "&field=image_time:datetime&field=model:string&field=detected_at:datetime&field=note:string"


@pytest.fixture
def provider():
    from mikage.processing_provider import train_algorithm
    from mikage.processing_provider.provider import SatObsProvider

    p = SatObsProvider()
    QgsApplication.processingRegistry().addProvider(p)
    yield train_algorithm
    train_algorithm.set_book(lambda: None)
    QgsApplication.processingRegistry().removeProvider(p)
    QgsProject.instance().clear()


def rect(x, y, w=40.0, h=10.0):
    """A rectangle in UTM metres from the corner (x, y) off the origin."""
    x0, y0 = X0 + x, Y0 + y
    return QgsGeometry.fromRect(QgsRectangle(x0, y0, x0 + w, y0 + h))


def lonlat(x, y):
    p = QgsCoordinateTransform(UTM, WGS84, QgsProject.instance()).transform(QgsPointXY(X0 + x, Y0 + y))
    return p.x(), p.y()


def layer(rows, fields="field=class:string&field=score:double&field=image_id:string", kind="Polygon", crs="EPSG:32654", name="det",
          add=True):
    out = QgsVectorLayer(f"{kind}?crs={crs}&{fields}", name, "memory")
    features = []
    for geometry, values in rows:
        f = QgsFeature(out.fields())
        f.setGeometry(geometry)
        for k, v in values.items():
            f[k] = v
        features.append(f)
    out.dataProvider().addFeatures(features)
    out.updateExtents()
    if add:
        QgsProject.instance().addMapLayer(out)
    return out


def run(params, feedback=None):
    algorithm = QgsApplication.processingRegistry().algorithmById("mikage:detection_accuracy").create()
    context = QgsProcessingContext()
    context.setProject(QgsProject.instance())
    base = {"OUTPUT": "TEMPORARY_OUTPUT", "JUDGED_DETECTIONS": "TEMPORARY_OUTPUT", "JUDGED_TRUTHS": "TEMPORARY_OUTPUT"}
    results, ok = algorithm.run({**base, **params}, context, feedback or QgsProcessingFeedback())
    return results, ok, context


def plain(value):
    return None if value is None or (hasattr(value, "isNull") and value.isNull()) else value


def rows_of(context, layer_id, key):
    layer = context.getMapLayer(layer_id)
    return {f[key]: {n: plain(f[n]) for n in layer.fields().names()} for f in layer.getFeatures()}


def numbers(results):
    return tuple(results[k] for k in ("TP", "FP", "FN"))


def test_two_layers_by_iou_threshold_and_class(provider, tmp_path):
    dets = layer([
        (rect(0, 0), {"class": "ship", "score": 0.9, "image_id": "a"}),        # on truth 1 (IoU 0.6)
        (rect(2, 0), {"class": "ship", "score": 0.5, "image_id": "a"}),        # on truth 1 too: a duplicate
        (rect(200, 0), {"class": "plane", "score": 0.8, "image_id": "a"}),     # on truth 2 (IoU 1), another class
        (rect(500, 0), {"class": "ship", "score": 0.7, "image_id": "a"}),      # nothing there
    ])
    # The right answers in WGS 84 (another CRS than the detections).
    to_wgs84 = QgsCoordinateTransform(UTM, WGS84, QgsProject.instance())

    def wgs(g):
        g = QgsGeometry(g)
        g.transform(to_wgs84)
        return g

    truths = layer([
        (wgs(rect(10, 0)), {"kind": "Ship", "image_id": "a"}),
        (wgs(rect(200, 0)), {"kind": "ship", "image_id": "a"}),
        (wgs(rect(800, 0)), {"kind": "ship", "image_id": "a"}),
    ], fields="field=kind:string&field=image_id:string", crs="EPSG:4326", name="truth")
    report = tmp_path / "report.html"
    results, ok, context = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IOU": 0.5, "SAME_CLASS": True,
                                "SCORE_FIELD": "score", "CURVE": "TEMPORARY_OUTPUT", "REPORT": str(report)})
    assert ok
    assert numbers(results) == (1, 3, 2)
    assert results["PRECISION"] == 0.25 and results["RECALL"] == pytest.approx(1 / 3)
    judged = rows_of(context, results["JUDGED_DETECTIONS"], "det_id")
    assert [(j["result"], j["judgement"]) for j in judged.values()] == [
        ("TP", "正検出"), ("FP", "誤検出（重複）"), ("FP", "誤検出（クラス違い）"), ("FP", "誤検出")]
    assert judged["1"]["iou"] == pytest.approx(30 * 10 / (50 * 10), abs=0.001) and judged["1"]["truth_id"] == "1"
    truth_rows = rows_of(context, results["JUDGED_TRUTHS"], "truth_id")
    assert [(t["result"], t["judgement"], t["shape"]) for t in truth_rows.values()] == [
        ("TP", "正検出", "外形"), ("FN", "見落とし（クラス違い）", "外形"), ("FN", "見落とし", "外形")]
    assert truth_rows["1"]["det_id"] == "1" and truth_rows["1"]["det_score"] == 0.9
    table = rows_of(context, results["OUTPUT"], "class")
    # Classes as written (their agreement is capitals aside).
    assert list(table)[0] == "（全体）" and set(table) == {"（全体）", "Ship", "ship", "plane"}
    assert (table["（全体）"]["tp"], table["（全体）"]["fp"], table["（全体）"]["fn"]) == (1, 3, 2)
    curve = context.getMapLayer(results["CURVE"])
    assert [f["score"] for f in curve.getFeatures() if f["class"] == "（全体）"] == [0.9, 0.8, 0.7, 0.5]
    html = report.read_text(encoding="utf-8")
    assert "<svg" in html and "det" in html and "truth（レイヤー）" in html and "画像ごと（1 枚）" in html
    assert results["REPORT"] == str(report)

    # A lower threshold: the duplicate is still a duplicate; class agreement off: the plane finds the ship.
    results, ok, _ = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IOU": 0.5, "SAME_CLASS": False, "SCORE_FIELD": "score"})
    assert ok and numbers(results) == (2, 2, 1)
    # A stricter IoU: the first detection (0.6) no longer matches; the second (IoU 320 / 480 with truth 1) does.
    results, ok, context = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IOU": 0.65, "SAME_CLASS": True, "SCORE_FIELD": "score"})
    assert ok and numbers(results) == (1, 3, 2)
    judged = rows_of(context, results["JUDGED_DETECTIONS"], "det_id")
    assert judged["1"]["result"] == "FP" and judged["2"]["result"] == "TP"


def test_by_image_only_and_points(provider):
    dets = layer([
        (rect(0, 0), {"class": "a", "score": 0.9, "image_id": "img1"}),
        (rect(100, 0), {"class": "a", "score": 0.8, "image_id": "img1"}),
    ])
    x, y = X0 + 20, Y0 + 5
    truths = layer([
        (QgsGeometry.fromPointXY(QgsPointXY(x, y)), {"kind": "a", "image_id": "img1"}),          # inside detection 1
        (QgsGeometry.fromPointXY(QgsPointXY(x + 100, y)), {"kind": "a", "image_id": "img2"}),    # inside detection 2, another image
    ], fields="field=kind:string&field=image_id:string", kind="Point", name="points")
    feedback = Notes()
    results, ok, context = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IOU": 0.5}, feedback)
    assert ok and numbers(results) == (1, 1, 0)
    assert any("検出のない画像の正解 1 件は対象外" in m for m in feedback.notes)
    truth_rows = rows_of(context, results["JUDGED_TRUTHS"], "truth_id")
    assert truth_rows["1"]["shape"] == "点" and truth_rows["1"]["iou"] is None
    # No image field: compared as one.
    results, ok, _ = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IOU": 0.5, "IMAGE_FIELD": ""})
    assert ok and numbers(results) == (2, 0, 0)
    # Points both: by distance.
    point_dets = layer([(QgsGeometry.fromPointXY(QgsPointXY(x + 4, y)), {"class": "a", "score": 0.5, "image_id": "img1"})], kind="Point")
    results, ok, _ = run({"DETECTIONS": point_dets.id(), "TRUTHS": truths.id(), "NEAR": 5})
    assert ok and numbers(results) == (1, 0, 0)
    results, ok, _ = run({"DETECTIONS": point_dets.id(), "TRUTHS": truths.id(), "NEAR": 3})
    assert ok and numbers(results) == (0, 1, 1)
    # The area evaluated: the first pair only.
    lo_x, lo_y = lonlat(-5, -5)
    hi_x, hi_y = lonlat(50, 20)
    results, ok, _ = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "IMAGE_FIELD": "",
                          "EXTENT": f"{lo_x},{hi_x},{lo_y},{hi_y} [EPSG:4326]"})
    assert ok and numbers(results) == (1, 0, 0)
    # A score floor needs a score field and leaves the low ones out.
    results, ok, _ = run({"DETECTIONS": dets.id(), "TRUTHS": truths.id(), "SCORE_FIELD": "score", "MIN_SCORE": 0.85, "IMAGE_FIELD": ""})
    assert ok and numbers(results) == (1, 0, 1)


class Notes(QgsProcessingFeedback):
    def __init__(self):
        super().__init__()
        self.notes, self.errors = [], []

    def pushInfo(self, info):  # noqa: N802 (QGIS's name)
        self.notes.append(info)

    def reportError(self, error, fatalError=False):  # noqa: N802,N803 (QGIS's names)
        self.errors.append(error)


def record(i, image, x, y, kind="船舶 > 支援船", present=True, **more):
    lon, lat = lonlat(x, y)
    return Observation(f"r{i}", image, image, 1764201600000, f"o{i}", f"対象物{i}", kind, "停泊", present, "", lon, lat, 0, 0, **more)


class Book:
    def __init__(self, records, areas=()):
        self.records = list(records)
        self.areas = list(areas)
        self.label = "テスト"

    def taxonomy(self):
        return default_taxonomy() + [Taxon(["船舶", "支援船"], specs={"別名": "補給艦"})]


class SharedBook(Book):
    """A shared store: asked in the run, refused on the main thread as Esri's requests are."""

    scoped = True

    def __init__(self, records, areas=()):
        super().__init__([])
        self.held, self.held_areas, self.asked = list(records), list(areas), []

    def _check(self):
        from mikage.qgis_io.network import on_main_thread

        if on_main_thread():
            raise RuntimeError("Esri への要求は QgsTask の中で実行")

    def fetch(self, query):
        self._check()
        self.asked.append(query.image_ids)
        return [o for o in self.held if o.image_id in query.image_ids]

    def fetch_areas(self, image_ids=()):
        self._check()
        return [a for a in self.held_areas if a.image_id in image_ids]


def detection_layer():
    """The plugin's own detection: its classes the model's (補給艦 is a 別名 of 船舶 > 支援船)."""
    return layer([
        (rect(0, 0), {"class": "補給艦", "score": 0.9, "image_id": "a.tif", "model": "m"}),     # on r1's outline
        (rect(100, 0), {"class": "補給艦", "score": 0.8, "image_id": "a.tif", "model": "m"}),   # r2's point inside
        (rect(300, 0), {"class": "補給艦", "score": 0.7, "image_id": "a.tif", "model": "m"}),   # in a 不可範囲
        (rect(400, 0), {"class": "航空機", "score": 0.6, "image_id": "a.tif", "model": "m"}),   # nothing there
    ], fields=DETECTION_FIELDS, name="物体検出（m）")


def records_and_areas():
    records = [
        record(1, "a.tif", 20, 5, length=40.0, width=10.0, heading=90.0),       # an outline (UTM's grid is near north here)
        record(2, "a.tif", 120, 5),                                              # a point
        record(3, "a.tif", 600, 5, length=40.0, width=10.0, heading=90.0),     # missed
        record(4, "a.tif", 700, 5, present=False),                              # 消失
        record(5, "a.tif", 800, 5, quantity=3),                                 # a group
        record(6, "b.tif", 20, 5),                                               # another image
        record(7, "a.tif", 900, 5, deleted_at=1),                               # deleted
    ]
    ring = [list(lonlat(x, y)) for x, y in ((290, -10), (360, -10), (360, 30), (290, 30), (290, -10))]
    areas = [ObsArea("u1", "a.tif", "a.tif", None, ring, "", 0, 0, unseen="雲")]
    return records, areas


def test_against_the_records_of_the_detection_layers_images(provider, tmp_path):
    records, areas = records_and_areas()
    provider.set_book(lambda: Book(records, areas))
    dets = detection_layer()
    feedback = Notes()
    report = tmp_path / "r.html"
    results, ok, context = run({"DETECTIONS": dets.id(), "SCORE_FIELD": "score", "REPORT": str(report)}, feedback)
    assert ok, feedback.errors
    assert numbers(results) == (2, 1, 1)
    judged = rows_of(context, results["JUDGED_DETECTIONS"], "det_id")
    assert {k: (v["result"], v["class"], v["truth_id"]) for k, v in judged.items()} == {
        "1": ("TP", "船舶 > 支援船", "r1"), "2": ("TP", "船舶 > 支援船", "r2"), "4": ("FP", "航空機", None)}
    assert judged["1"]["iou"] > 0.9 and judged["2"]["iou"] is None
    truth_rows = rows_of(context, results["JUDGED_TRUTHS"], "truth_id")
    assert {k: (v["result"], v["shape"], v["name"]) for k, v in truth_rows.items()} == {
        "r1": ("TP", "外形", "対象物1"), "r2": ("TP", "点", "対象物2"), "r3": ("FN", "外形", "対象物3")}
    text = "\n".join(feedback.notes)
    assert "不可範囲の中の検出 1 件は対象外" in text
    assert "正解にしない地物: 消失 1 件" in text and "数量 2 以上 1 件" in text and "削除済み 1 件" in text
    assert "観測記録（テスト）" in report.read_text(encoding="utf-8") and "船舶 &gt; 支援船" in report.read_text(encoding="utf-8")
    # 報告は大分類のみ: the report by 大分類, the judgements and the other layers as they were.
    results, ok, context = run({"DETECTIONS": dets.id(), "SCORE_FIELD": "score", "REPORT": str(report), "TOP_CLASS": True})
    html = report.read_text(encoding="utf-8")
    assert ok and numbers(results) == (2, 1, 1)
    assert "大分類ごと" in html and "<td>船舶</td>" in html and "支援船" not in html and "報告のクラス" in html
    assert "船舶 > 支援船" in rows_of(context, results["OUTPUT"], "class")
    assert rows_of(context, results["JUDGED_DETECTIONS"], "det_id")["1"]["class"] == "船舶 > 支援船"
    # Class agreement: the aircraft detection does not find a ship even off its classes' agreement (nothing there).
    results, ok, _ = run({"DETECTIONS": dets.id(), "SAME_CLASS": False})
    assert ok and numbers(results) == (2, 1, 1)


def test_what_the_ai_alone_says_is_no_right_answer(provider):
    """点検で自動継続 (tsudo 2026-12-24): the detection there is neither right nor wrong, and the record not missed."""
    records, areas = records_and_areas()
    unlooked = AiOrigin("AI検出", "検出", "9", 0.95, continuation="点検で自動継続")
    records[1] = replace(records[1], ai=unlooked)   # detected
    records[2] = replace(records[2], ai=unlooked)   # not detected
    records[0] = replace(records[0], ai=replace(unlooked, continuation="自動継続"))
    provider.set_book(lambda: Book(records, areas))
    feedback = Notes()
    results, ok, context = run({"DETECTIONS": detection_layer().id()}, feedback)
    assert ok, feedback.errors
    assert numbers(results) == (1, 1, 0)
    assert set(rows_of(context, results["JUDGED_DETECTIONS"], "det_id")) == {"1", "4"}
    text = "\n".join(feedback.notes)
    assert "点検で自動継続の記録の場所の検出 1 件は対象外" in text and "点検で自動継続（人による個別の確認なし） 2 件" in text


def test_a_shared_store_is_asked_in_a_task(provider):
    records, areas = records_and_areas()
    book = SharedBook(records, areas)
    provider.set_book(lambda: book)
    results, ok, _ = run({"DETECTIONS": detection_layer().id()})
    assert ok and numbers(results) == (2, 1, 1)
    assert book.asked == [("a.tif",)]


def test_the_results_layer_of_an_image(provider):
    """AI 結果's layer of one image: its image from the layer, its 種別 from `kind`, its id from `result_id`."""
    from mikage.qgis_io.ai_results_io import RESULTS_OF

    records, areas = records_and_areas()
    provider.set_book(lambda: Book(records, areas))
    to_wgs84 = QgsCoordinateTransform(UTM, WGS84, QgsProject.instance())
    g = rect(0, 0)
    g.transform(to_wgs84)
    results_layer = layer([(g, {"result_id": "R-9", "class": "boat", "kind": "船舶", "score": 0.7})],
                          fields="field=result_id:string&field=class:string&field=kind:string&field=score:double", crs="EPSG:4326",
                          name="外部 AI 結果")
    results_layer.setCustomProperty(RESULTS_OF, "a.tif")
    results, ok, context = run({"DETECTIONS": results_layer.id()})
    assert ok and numbers(results) == (1, 0, 2)
    judged = rows_of(context, results["JUDGED_DETECTIONS"], "det_id")
    assert judged["R-9"]["class"] == "船舶" and judged["R-9"]["image_id"] == "a.tif"


def test_refused_without_records_or_image(provider):
    dets = layer([(rect(0, 0), {"class": "a", "score": 0.9})], fields="field=class:string&field=score:double")
    feedback = Notes()
    _, ok, _ = run({"DETECTIONS": dets.id()}, feedback)
    assert not ok and any("観測記録の保存先が未選択" in e for e in feedback.errors)
    provider.set_book(lambda: Book([]))
    feedback = Notes()
    _, ok, _ = run({"DETECTIONS": dets.id()}, feedback)
    assert not ok and any("検出レイヤーに画像 ID なし" in e for e in feedback.errors)
    feedback = Notes()
    _, ok, _ = run({"DETECTIONS": dets.id(), "TRUTHS": dets.id(), "MIN_SCORE": 0.5, "IMAGE_FIELD": ""}, feedback)
    assert ok


def test_the_judged_layers_look():
    from mikage.processing_provider.accuracy_algorithm import JudgedLook, TableLook

    judged = layer([(rect(0, 0), {"result": "TP"})], fields="field=result:string&field=judgement:string&field=iou:double", add=False)
    JudgedLook("判定つきの検出", ("TP", "FP")).postProcessLayer(judged, None, None)
    renderer = judged.renderer()
    assert isinstance(renderer, QgsCategorizedSymbolRenderer) and renderer.classAttribute() == "result"
    assert [(c.value(), c.label()) for c in renderer.categories()] == [("TP", "正検出"), ("FP", "誤検出")]
    assert judged.name() == "判定つきの検出" and judged.attributeDisplayName(1) == "判定"
    table = QgsVectorLayer("None?field=precision:double", "t", "memory")
    TableLook("精度評価の結果").postProcessLayer(table, None, None)
    assert table.name() == "精度評価の結果" and table.attributeDisplayName(0) == "適合率"


def test_the_dialog_starts_with_the_ai_results():
    from mikage.processing_provider.accuracy_algorithm import default_inputs
    from mikage.qgis_io.ai_results_io import RESULTS_OF

    plain = layer([], fields="field=name:string", add=False)
    detected = layer([], fields=DETECTION_FIELDS, add=False)
    external = layer([], fields="field=result_id:string&field=kind:string", add=False)
    external.setCustomProperty(RESULTS_OF, "img")
    assert default_inputs([plain, detected, external], external) == {"DETECTIONS": external.id()}
    assert default_inputs([plain, detected, external], plain) == {"DETECTIONS": detected.id(), "SCORE_FIELD": "score"}
    assert default_inputs([plain], plain) == {}
