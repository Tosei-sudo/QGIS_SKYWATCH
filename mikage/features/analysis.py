"""
解析・処理: データ分析 (ミカゲと話す, which was データに質問 here, is features/chat.py), the Processing algorithms' dialogs (パンシャープン, 変化抽出, 自動位置合わせ,
土地被覆分類, 簡易オルソ補正, CMYK を RGB に変換, 測地線バッファ, 正距方位での重心, 移動体と検出の照合) and 「サーバー処理…」.
"""
from __future__ import annotations

import logging
import os

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer

from ..core.obs.api import alert_load_satellite_rows
from ..core.plan.api import NO_NAMES
from ..processing_provider.pansharpen_algorithm import default_inputs
from ..ui.analysis_dock import AnalysisDock
from ..ui.gp_dialog import RemoteProcessingDialog
from .base import DockSpec, Feature, close, tr

log = logging.getLogger(__name__)

#: 変化抽出's dialog opens after this long at the latest (ms), the satellites' kinds read or not.
KINDS_WAIT_MS = 3000

#: The vector algorithms of the menu: (icon, algorithm, entry).
VECTOR_ALGORITHMS = (("geodesic_buffer", "mikage:geodesic_buffer", "測地線バッファ…"),
                     ("geodesic_centroid", "mikage:geodesic_centroids", "正距方位での重心…"),
                     ("moving_match", "mikage:moving_match", "移動体と検出の照合…"))


def _layers() -> list:
    return list(QgsProject.instance().mapLayers().values())


class Analysis(Feature):
    COMMANDS = ("open_pansharpen", "open_change", "open_align", "open_classify", "open_simple_ortho", "open_cmyk_to_rgb", "open_vector_algorithm",
                "open_remote_processing", "open_analysis_web")

    def __init__(self, host):
        super().__init__(host)
        #: 「サーバー処理」, once opened.
        host.remote_dialog = None
        #: 変化抽出's dialog waits for the satellites' kinds: what opens it (once), None when none waits.
        self._change_waits = None
        #: 「統合データ分析（ブラウザ）」's web server (qgis_io/analysis_web.py), once opened.
        host.analysis_web = None
        #: A dashboard's 「MIKAGE の地図で見る」 (ui/dashboard_map.py), with the server.
        host.dashboard_map = None
        #: The dashboards' 入力 (ui/dash_inputs_web.py: MIKAGE writes what a part says), with the server.
        host.dash_inputs = None
        #: The dashboards' 表示 (ui/dash_views_web.py: what a part cannot read by itself), with the server.
        host.dash_views = None
        host.ports.analysis = lambda: host.docks.get("SatObsAnalysis")
        # The page opened on one of its screens (新着画像 of features/images.py).
        host.ports.analysis_web = lambda: self

    def connect(self) -> None:
        # The server starts with the settings file: the page's address (a bookmark, a page left open, a dashboard's link) answers at once.
        self.context.configChanged.connect(self._start_server)
        self._start_server()

    def dock_specs(self) -> dict:
        iface, context, settings, window = self.iface, self.context, self.host.open_settings, self.window()
        return {"SatObsAnalysis": DockSpec("データ分析", "analysis", lambda: AnalysisDock(iface, context, settings, window))}

    def add_actions(self) -> None:
        # 「統合データ分析（ブラウザ）」: the page of mikage-analysis (SQL・SPARQL・地図・ネットワーク図), read through MIKAGE.
        self.entry("analysis_web", "統合データ分析（ブラウザ）", "open_analysis_web")
        # 「パンシャープン…」: the Processing algorithm's dialog (the algorithm also in the Processing toolbox).
        self.entry("pansharpen", "パンシャープン…", "open_pansharpen")
        self.entry("change", "変化抽出（2 時期）…", "open_change")
        self.entry("align", "自動位置合わせ…", "open_align")
        self.entry("classify", "土地被覆分類…", "open_classify")
        self.entry("simple_ortho", "簡易オルソ補正…", "open_simple_ortho")
        self.entry("cmyk_to_rgb", "CMYK を RGB に変換…", "open_cmyk_to_rgb")
        for name, algorithm, label in VECTOR_ALGORITHMS:
            self.entry(name, label, lambda a=algorithm: self.host.open_vector_algorithm(a))
        # 「サーバー処理…」: a task of a geoprocessing / OGC Processes service as a Processing algorithm.
        self.entry("gp", "サーバー処理…", "open_remote_processing")

    def open_pansharpen(self) -> None:
        """The algorithm's dialog, with the finest one-band image as pan and a multi-band one as ms."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        processing.execAlgorithmDialog("mikage:pansharpen", default_inputs(_layers(), self.iface.activeLayer()))

    def open_change(self) -> None:
        """
        The algorithm's dialog, with the two earliest images (else the lowest two in the list) of one kind of sensor, the
        earlier as before. With three images or more the satellites' kinds are read first (kept for a while; KINDS_WAIT_MS).
        """
        from ..processing_provider.change_algorithm import comparable
        from ..qgis_io.tasks import run_task

        if self._change_waits is not None:  # (pressed again meanwhile)
            return
        catalogs = list(self.context.config.satellite_catalogs or [])
        if not catalogs or len(comparable(_layers())) < 3:
            self._show_change()
            return

        def show(found=((), None)) -> None:
            if self._change_waits is show:
                self._change_waits = None
                self._show_change(*found)

        def work(task):
            client = self.context.esri()
            return alert_load_satellite_rows(client, catalogs, task.isCanceled)[0], self.context.satellite_names(client, task.isCanceled)

        self._change_waits = show
        # (The dialog runs its own event loop: outside the task's signal.)
        run_task(tr("衛星の種別の取得"), work, lambda found: QTimer.singleShot(0, lambda: show(found)), lambda _message: QTimer.singleShot(0, show))
        QTimer.singleShot(KINDS_WAIT_MS, show)

    def _show_change(self, rows=(), names=None) -> None:
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.change_algorithm import default_inputs as change_inputs
        from ..qgis_io.map_view_io import kind_of_layer
        from ..qgis_io.obs_images import SatelliteLookup, observed_image

        lookup = SatelliteLookup(self.context.known_satellite_choices(), tuple(self.context.config.image_catalogs))
        processing.execAlgorithmDialog("mikage:change", change_inputs(
            _layers(), lambda layer: observed_image(layer).time, lambda layer: kind_of_layer(layer, lookup, rows, names or NO_NAMES)))

    def open_align(self) -> None:
        """The algorithm's dialog, with the active image to align and the finest other as the reference."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.align_algorithm import default_inputs as align_inputs

        processing.execAlgorithmDialog("mikage:align", align_inputs(_layers(), self.iface.activeLayer()))

    def open_classify(self) -> None:
        """The algorithm's dialog, with the active image and a polygon layer for the training."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.classify_algorithm import default_inputs as classify_inputs

        processing.execAlgorithmDialog("mikage:classify", classify_inputs(_layers(), self.iface.activeLayer()))

    def open_simple_ortho(self) -> None:
        """The algorithm's dialog, with the active image and a DEM-like layer."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.ortho_algorithm import default_inputs as ortho_inputs

        processing.execAlgorithmDialog("mikage:simple_ortho", ortho_inputs(_layers(), self.iface.activeLayer()))

    def open_cmyk_to_rgb(self) -> None:
        """The algorithm's dialog, with the active image (else the first with four bands or more)."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        from ..processing_provider.cmyk_algorithm import default_inputs as cmyk_inputs

        processing.execAlgorithmDialog("mikage:cmyk_to_rgb", cmyk_inputs(_layers(), self.iface.activeLayer()))

    def open_vector_algorithm(self, algorithm: str) -> None:
        """A vector algorithm's dialog, with the active vector layer as its input."""
        import processing  # QGIS's Processing plugin (loaded with QGIS)

        layer = self.iface.activeLayer()
        if algorithm == "mikage:moving_match":
            from ..processing_provider.moving_match_algorithm import default_inputs as match_inputs

            inputs = match_inputs(_layers(), layer)
        else:
            inputs = {"INPUT": layer.id()} if isinstance(layer, QgsVectorLayer) else {}
        processing.execAlgorithmDialog(algorithm, inputs)

    def open_remote_processing(self) -> None:
        host = self.host
        if host.remote_dialog is None:
            host.remote_dialog = RemoteProcessingDialog(self.context, self.window())
        host.remote_dialog.prepare()
        host.remote_dialog.show()
        host.remote_dialog.raise_()

    def open_analysis_web(self) -> None:
        """The page in the browser (the default one, or Chrome: qgis_io/browser_io.py), served by MIKAGE on this PC (its settings file and sign-in)."""
        self.open_page()

    def _web(self):
        from ..qgis_io.analysis_web import AnalysisWeb

        host = self.host
        if host.analysis_web is None:
            from ..ui.dashboard_map import DashboardMap

            # 新着画像's addresses (core/feed.py), given by features/images.py; a dashboard's 「MIKAGE の地図で見る」.
            host.dashboard_map = DashboardMap(self.iface)
            host.analysis_web = AnalysisWeb(self.context, feed=lambda: getattr(self.ports, "feed", lambda: None)(),
                                            show_on_map=host.dashboard_map.show, inputs=self._inputs, views=self._views, allows=host.allows)
        return host.analysis_web

    def _inputs(self):
        """The dashboards' 入力 addresses (core/dash_inputs.Inputs), made as the server starts."""
        from ..ui.dash_inputs_web import DashInputsWeb

        host = self.host
        if host.dash_inputs is None:
            host.dash_inputs = DashInputsWeb(self.iface, self.context, self.ports, host.allows)
        return host.dash_inputs.inputs

    def _views(self):
        """The dashboards' 表示 addresses (core/dash_views.Views), made as the server starts."""
        from ..ui.dash_views_web import DashViewsWeb

        host = self.host
        if host.dash_views is None:
            self._inputs()
            host.dash_views = DashViewsWeb(host.dash_inputs)
        return host.dash_views.views

    def _start_server(self) -> None:
        """With a settings file: the server now (the page opens from its address without MIKAGE's menu, 2026-12-23)."""
        from ..qgis_io import analysis_web

        config = self.context.config
        if not analysis_web.AUTOSTART or config is None or not os.path.isfile(analysis_web.PAGE):
            return
        try:
            self._web().start()
        except OSError as error:
            log.warning("統合データ分析のサーバーの起動に失敗: %s", error)

    def open_page(self, view: str = "") -> bool:
        """
        The page in the browser (qgis_io/browser_io.py) on one of its screens (`view`: its
        address's #…, 新着画像 `feed`); False when it cannot open (why in the message bar).
        """
        from qgis.core import Qgis

        try:
            self._web().open(view)
        except OSError as error:
            title = tr("新着画像") if view == "feed" else tr("統合データ分析")
            self.iface.messageBar().pushMessage(title, tr("読み込みに失敗: {0}").format(error), Qgis.MessageLevel.Warning, 8)
            return False
        return True

    def open_builder(self) -> None:
        """設定ファイル作成ツール in the browser (features/config_item.py's entry), from the same server. Raises OSError."""
        self._web().open_builder()

    def unload(self) -> None:
        self._change_waits = None
        try:
            self.context.configChanged.disconnect(self._start_server)
        except (TypeError, RuntimeError):
            pass
        if self.host.analysis_web is not None:
            self.host.analysis_web.stop()
            self.host.analysis_web = None
        if self.host.dashboard_map is not None:
            self.host.dashboard_map.close_down()
            self.host.dashboard_map = None
        self.host.dash_views = None
        if self.host.dash_inputs is not None:
            self.host.dash_inputs.close_down()
            self.host.dash_inputs = None
        if "SatObsAnalysis" in self.docks:
            self.docks["SatObsAnalysis"].close_all()
        close(self.host.remote_dialog)
        self.host.remote_dialog = None
