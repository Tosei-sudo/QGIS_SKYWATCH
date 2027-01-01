"""
AI: the AI results of the image recorded on (shown by 観測記録), 「物体検出（AI）…」「AI 学習（物体検出）…」「教師データセットの作成…」, 「観測記録をピクセル座標で
書き出す…」, the annotations' conversions, 「クリック抽出（AI）」, 「検出結果を DB へ転記…」 and 「AI 検出の精度評価…」.
"""
from __future__ import annotations

from qgis.core import QgsProject

from ..core.ai_results import result_sources
from ..processing_provider import train_algorithm
from ..qgis_io import tickets_io
from ..qgis_io.ai_shift_io import AiShiftKeeper
from ..qgis_io.closing import delete_later
from ..ui.ai_results_feed import AiResultsFeed
from ..ui.segment_tool import SegmentTool
from ..ui.transfer_dialog import TransferDialog
from .base import Feature, close, tr


def _layers() -> list:
    return list(QgsProject.instance().mapLayers().values())


class Ai(Feature):
    COMMANDS = ("open_detect", "open_train", "open_dataset", "open_points_to_boxes", "open_dataset_points_to_boxes", "open_pixel_boxes", "open_transfer",
                "open_accuracy", "open_outline")

    def __init__(self, host):
        super().__init__(host)
        #: 「クリック抽出（AI）」's map tool and 「検出結果を DB へ転記」, once opened.
        host.segment = None
        host.transfer_dialog = None
        #: The layers of the plugin's AI moved with their images (位置ずらし).
        host.ai_shift_keeper = None
        #: The AI results of the image recorded on (ui/ai_results_feed.py), which 観測記録 shows.
        host.ai_results = None
        host.ports.ai_results = lambda: host.ai_results

    def start(self) -> None:
        # Before the docks: a layer of the plugin's AI follows its image from the start (the results are read once moved).
        self.host.ai_shift_keeper = AiShiftKeeper()
        self.host.ai_results = AiResultsFeed(self.iface, self.context, lambda: self.ports.observations(), self.host.allows)

    def connect(self) -> None:
        # The training reads the records the observation dock read.
        train_algorithm.set_book(lambda: getattr(self.ports.observations(), "book", None))
        # And tells the ticket it was done for (its 詳細パラメータ).
        train_algorithm.set_desk(lambda: tickets_io.desk_of(self.context) if tickets_io.usable(self.context) else None)

    def add_actions(self) -> None:
        # The AI tools: 「物体検出（AI）…」 as a Processing algorithm (its models from the settings file), 「クリック抽出（AI）」 as a map tool.
        self.entry("ai_detect", "物体検出（AI）…", "open_detect")
        self.entry("ai_train", "AI 学習（物体検出）…", "open_train")
        # The records of one or two points measured on their images, one after another: a screen of 統合データ分析 (core/dash_inputs/outline.py).
        self.entry("outline_input", "外形の入力（ブラウザ）", "open_outline")
        self.entry("ai_dataset", "教師データセットの作成…", "open_dataset")
        # The records as boxes in their image files' pixels (GeoJSON), for training elsewhere.
        self.entry("ai_pixel_boxes", "観測記録をピクセル座標で書き出す…", "open_pixel_boxes")
        # 「アノテーション変換」: point annotations as boxes turned to the object (a layer, or a training dataset).
        self.entry("ai_boxes", "アノテーション変換（点→矩形）…", "open_points_to_boxes")
        self.entry("ai_dataset_boxes", "アノテーション変換（教師データセット）…", "open_dataset_points_to_boxes")
        segment = self.entry("ai_segment", "クリック抽出（AI）", name="SatObsSegment")
        self.host.segment = SegmentTool(self.iface, self.context, segment, self.window())
        self.entry("ai_transfer", "検出結果を DB へ転記…", "open_transfer")
        # The detections against the right answers (the records, or a layer): precision, recall, F1, the PR curve.
        self.entry("ai_accuracy", "AI 検出の精度評価…", "open_accuracy")

    def open_detect(self) -> None:
        """The algorithm's dialog, with the active image (else the first), the map's extent and the screen's pixel size."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.detect_algorithm import default_inputs as detect_inputs

        processing.execAlgorithmDialog("mikage:detect", detect_inputs(_layers(), self.iface.activeLayer(), self.iface.mapCanvas()))

    def open_train(self) -> None:
        """The training algorithm's dialog, with the active image (else the first)."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.train_algorithm import default_inputs as train_inputs

        processing.execAlgorithmDialog("mikage:train_detector", train_inputs(_layers(), self.iface.activeLayer()))

    def open_dataset(self) -> None:
        """The dialog making a training dataset of images outside the catalog."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        processing.execAlgorithmDialog("mikage:make_dataset", {})

    def open_pixel_boxes(self) -> None:
        """「観測記録をピクセル座標で書き出す」 with the active image (else the first)."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.pixel_box_algorithm import default_inputs as pixel_inputs

        processing.execAlgorithmDialog("mikage:records_to_pixel_boxes", pixel_inputs(_layers(), self.iface.activeLayer()))

    def open_outline(self) -> None:
        page = self.ports.analysis_web()
        if page is not None:
            page.open_page("outline")

    def open_accuracy(self) -> None:
        """「AI 検出の精度評価」 with the active AI results (else those of the active image), the records as the right answers."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.accuracy_algorithm import default_inputs as accuracy_inputs

        processing.execAlgorithmDialog("mikage:detection_accuracy", accuracy_inputs(_layers(), self.iface.activeLayer()))

    def open_points_to_boxes(self) -> None:
        """「アノテーション変換（点→矩形）」 with the active point layer and image."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.annotation_algorithm import default_inputs as box_inputs

        processing.execAlgorithmDialog("mikage:points_to_boxes", box_inputs(_layers(), self.iface.activeLayer()))

    def open_dataset_points_to_boxes(self) -> None:
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        processing.execAlgorithmDialog("mikage:dataset_points_to_boxes", {})

    def open_transfer(self) -> None:
        host = self.host
        if host.transfer_dialog is None:
            host.transfer_dialog = TransferDialog(self.context, lambda text: self.iface.messageBar().pushInfo(tr("検出結果を DB へ転記"), text),
                                                  self.window(), repoint=self.repoint_sent)
        host.transfer_dialog.prepare(self.iface.activeLayer())
        host.transfer_dialog.show()
        host.transfer_dialog.raise_()

    def repoint_sent(self, layer, output, moves: list) -> None:
        """
        The records (and 誤検出 checked areas) made from a detection layer's features before they were sent, pointed at the
        table's rows (2026-11-27: so a record names the row in the database).
        """
        dock = self.ports.observations()
        if dock is None or getattr(dock, "book", None) is None:
            return
        sources = result_sources(self.context.config)
        tables = {s.label for s in sources}
        # The table as its results are named (「（転記先）」 when an aiResultSources entry has its label).
        label = next((s.label for s in sources if s.detections and s.url == output.url), output.label)
        moves = [(at, fid, label, oid) for at, fid, _label, oid in moves]
        name = layer.name()
        dock.do(tr("転記先の ID に付け替え"), lambda b: b.repoint_ai(moves, tables, name))

    def unload(self) -> None:
        host = self.host
        if host.ai_shift_keeper is not None:
            host.ai_shift_keeper.unload()
            host.ai_shift_keeper = None
        train_algorithm.set_book(lambda: None)
        train_algorithm.set_desk(lambda: None)
        close(host.segment)
        host.segment = None
        close(host.transfer_dialog)
        host.transfer_dialog = None

    def unload_after_docks(self) -> None:
        # After the docks that show them.
        if self.host.ai_results is not None:
            self.host.ai_results.close_down()
            delete_later(self.host.ai_results)
            self.host.ai_results = None
