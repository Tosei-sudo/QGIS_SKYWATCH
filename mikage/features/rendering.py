"""
地図の描画: 地図の描画を速くする設定 (`rasterSpeed`: GDAL's options, QGIS's once), MIKAGE の速い描画, 拡大時の補間,
縮小・拡大・回転をなめらかに, 大きな画像を粗い表示から, 縮小時のピラミッド, 座標系の違う画像の置き直し, 周囲の先描き,
接続の切れた画像の開き直し, 戻らない描画のスレッドの補充, 見えている範囲だけを描く (web services' layers), the overviews of the images added (`overviews`), large images on network folders read from a copy on this PC
(`localCopy`), images slow to draw made into a COG in the background and read there (`localCopy.cog`) and complex
SAR images shown as amplitude (`complexImages`).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import Qgis, QgsMessageLog, QgsProject
from qgis.PyQt.QtWidgets import QPushButton

from ..core.enhance.api import image_rule_for
from ..core.raster_speed import shown as shown_option
from ..qgis_io import (
    cleaning, coarser_level, cog_io, complex_sar, draw_threads, fast_draw, image_draw, lagrange, layer_reach, local_copy_io, overviews_io,
    placement_io, raster_speed, reconnect, smooth_read, surround, warp_draw,
)
from ..qgis_io.closing import delete_later
from ..qgis_io.layer_crs import own_crs
from ..qgis_io.preload import LOG_TAG
from ..ui.docks import push_message
from .base import Feature, disconnect, tr


class Rendering(Feature):
    COMMANDS = ("open_raster_speed",)

    def __init__(self, host):
        super().__init__(host)
        #: The settings file read once, QGIS's options looked at (once in a session).
        self._raster_read = False
        self._raster_tuned = False
        self._qgis_started = False
        self.raster_dialog = None
        #: MIKAGE の速い描画, 拡大時の補間 and 縮小時のピラミッド: the raster layers drawn by MIKAGE's renderers
        #: (qgis_io/fast_draw.py).
        self.fast_draw: Optional[fast_draw.FastDraw] = None
        #: 座標系の違う画像の置き直し: the raster layers' pipes drawn by MIKAGE's projector (qgis_io/warp_draw.py).
        self.warp_draw: Optional[warp_draw.WarpDraw] = None
        #: 縮小・拡大をなめらかに: the images' files read by MIKAGE, let go of in time (qgis_io/smooth_read.py).
        self.smooth_read: Optional[smooth_read.SmoothRead] = None
        #: 接続の切れた画像を開き直す: the layers whose file can no longer be read as it is open (qgis_io/reconnect.py).
        self.reconnect: Optional[reconnect.Reconnect] = None
        #: 周囲の先描き: the images and the base map around the map, for a drag (qgis_io/surround.py).
        self.surround: Optional[surround.SurroundDraw] = None
        #: 戻らない描画のスレッドの補充: QGIS's drawing threads that wait for good made up for (qgis_io/draw_threads.py).
        self.draw_threads: Optional[draw_threads.DrawThreads] = None
        #: 見えている範囲だけを描く: web services' layers QGIS would draw around the whole earth (qgis_io/layer_reach.py).
        self.layer_reach: Optional[layer_reach.LayerReach] = None
        self._overviews_ready = False
        self._overviews_waiting: list = []
        #: 裏で COG に変換 (`localCopy.cog`): the COG being made stops while the map is drawn (qgis_io/cog_io.py).
        self.draw_watch: Optional[cog_io.DrawWatch] = None

    def start(self) -> None:
        context = self.context
        context.configChanged.connect(self._overviews_changed)
        # 地図の描画を速くする設定 (`rasterSpeed`): GDAL's as the file says, QGIS's options once QGIS has started too.
        context.configChanged.connect(self._raster_speed_changed)
        # MIKAGE の速い描画 and 拡大時の補間 (Lagrange): as each person chose in 「地図の描画速度」; the magnification
        # Lagrange starts at and 縮小時のピラミッド: the settings file's, as last read (the latter off with the speed settings).
        lagrange.set_threshold(raster_speed.last_options().zoom_in_from)
        cleaning.set_on(raster_speed.last_options().cleaning)  # 画像補正「クリーニング（光学）」 offered (`rasterSpeed.cleaning`)
        coarser_level.set_limit(raster_speed.in_use().coarser())
        warp_draw.set_on(raster_speed.in_use().warp())
        surround.set_on(raster_speed.in_use().around())
        smooth_read.set_on(raster_speed.in_use().smoothly())
        image_draw.set_on(raster_speed.in_use().turned(), raster_speed.in_use().in_parts())
        self.smooth_read = smooth_read.SmoothRead()
        self.smooth_read.start()
        self.reconnect = reconnect.Reconnect()
        self.reconnect.start()
        self.fast_draw = fast_draw.FastDraw()
        self.fast_draw.refresh()
        self.warp_draw = warp_draw.WarpDraw()
        self.warp_draw.refresh()
        # (A broken pyramid about to be replaced: the images' readers let its files go first.)
        from ..qgis_io.overview_repair import repair
        repair.switching.connect(self.warp_draw.let_go)
        repair.switching.connect(self.smooth_read.let_go)
        repair.switching.connect(self.reconnect.let_go)
        # Images added in any way get overviews too (`overviews.scope` "all"), once the settings file is read;
        # complex SAR images are shown as amplitude first (`complexImages`). Before the docks' own layersAdded (imageRules).
        QgsProject.instance().layersAdded.connect(self._overview_layers_added)
        # 手元にコピーして見る (`localCopy`): a project saved names the images on the share, not their copies here.
        QgsProject.instance().writeProject.connect(self._project_written)
        QgsProject.instance().writeMapLayer.connect(self._layer_written)
        self.draw_watch = cog_io.DrawWatch()
        self.draw_watch.watch(self._map_canvases())
        self.surround = surround.SurroundDraw()
        self.surround.watch(self._map_canvases())
        self.draw_threads = draw_threads.DrawThreads()
        self.draw_threads.start()
        self.layer_reach = layer_reach.LayerReach()
        self.layer_reach.watch(self._map_canvases())

    def qgis_started(self) -> None:
        self._qgis_started = True
        self._tune_qgis()
        if self.draw_watch is not None:
            # (The map views opened with the project.)
            self.draw_watch.watch(self._map_canvases())
        if self.surround is not None:
            self.surround.watch(self._map_canvases())
        if self.layer_reach is not None:
            self.layer_reach.watch(self._map_canvases())

    # ---- 地図の描画を速くする設定 (qgis_io/raster_speed.py) ---------------------------------------------

    def _raster_speed_changed(self) -> None:
        if self.context is None or self.context.loading:
            return
        options = self.context.config.raster_speed
        raster_speed.remember_options(options)
        raster_speed.apply_gdal(options)
        redraw = lagrange.set_threshold(options.zoom_in_from) and lagrange.method() != lagrange.NEAREST
        redraw = cleaning.set_on(options.cleaning) or redraw
        if self.follow_speed(options) or redraw:
            for canvas in self._map_canvases():  # (拡大時の補間 from another magnification, クリーニング offered or not)
                canvas.refreshAllLayers()
        self._raster_read = True
        self._tune_qgis()

    def follow_speed(self, options=None) -> bool:
        """
        縮小・拡大・回転をなめらかに, 大きな画像を粗い表示から, 縮小時のピラミッド, 座標系の違う画像の置き直し and 周囲の先描き as
        the speed settings in use say (the settings file's, the person's 「高速描画の設定を使用」); whether the layers are to be drawn again (any of
        them but the last).
        """
        use = raster_speed.in_use(options)
        smooth, coarser = smooth_read.set_on(use.smoothly()), coarser_level.set_limit(use.coarser())
        changed = smooth or coarser
        if changed and self.fast_draw is not None:
            self.fast_draw.refresh()  # (MIKAGE's renderers on the layers, or QGIS's back)
        if image_draw.set_on(use.turned(), use.in_parts()):
            changed = True
        if warp_draw.set_on(use.warp()):
            changed = True
            if self.warp_draw is not None:
                self.warp_draw.refresh()
        if surround.set_on(use.around()) and self.surround is not None:
            self.surround.refresh()
        return changed

    def _map_canvases(self) -> list:
        try:
            return list(self.iface.mapCanvases())
        except (AttributeError, RuntimeError, TypeError):
            return [self.iface.mapCanvas()]

    def _tune_qgis(self) -> None:
        """QGIS's options slower than its defaults changed once in the profile, once QGIS has started and the settings file is read."""
        if self._raster_tuned or not (self._raster_read and self._qgis_started) or self.context is None:
            return
        self._raster_tuned = True
        changes = raster_speed.apply_qgis_once(self.context.config.raster_speed, self._map_canvases())
        QgsMessageLog.logMessage(tr("地図の描画: {s}").format(s=raster_speed.summary()), LOG_TAG, Qgis.MessageLevel.Info,
                                 notifyUser=False)
        if changes:
            self._tell_qgis_changes(changes)

    def _tell_qgis_changes(self, changes) -> None:
        """The message bar: which of QGIS's options were changed, 「詳しく…」 and 「元に戻す」."""
        bar = self.iface.messageBar()
        item = bar.createMessage(tr("地図の描画"), tr("描画の高速化のため QGIS のオプション {n} 件を変更（{names}）").format(
            n=len(changes), names="・".join(c.short for c in changes)))
        item.setToolTip("\n".join(f"{c.label}: {shown_option(c.key, c.before)} → {shown_option(c.key, c.after)}（{c.why}）"
                                   for c in changes))
        more = QPushButton(tr("詳細…"), item)
        more.clicked.connect(lambda _on=False: self.host.open_raster_speed())
        item.layout().addWidget(more)
        undo = QPushButton(tr("元に戻す"), item)

        def put_back(_on=False) -> None:
            back = raster_speed.revert_qgis(self._map_canvases())
            try:
                bar.popWidget(item)
            except RuntimeError:
                pass
            bar.pushInfo(tr("地図の描画"), tr("QGIS のオプション {n} 件を復元").format(n=len(back)))

        undo.clicked.connect(put_back)
        item.layout().addWidget(undo)
        push_message(bar, item, Qgis.MessageLevel.Info, 0)
        self._raster_message = item

    def open_raster_speed(self, parent=None):
        """「地図の描画の速さ」: what is set, turning it off and on, what only a person can change (modal over `parent`)."""
        from ..ui.raster_speed_dialog import RasterSpeedDialog

        if self.context is None:
            return None
        context = self.context
        if parent is not None:
            dialog = RasterSpeedDialog(lambda: context.config.raster_speed, self._map_canvases, parent, self.fast_draw,
                                       self.follow_speed, self.surround)
            try:
                dialog.exec()
            finally:
                delete_later(dialog)
            return None
        if self.raster_dialog is not None:
            delete_later(self.raster_dialog)
        self.raster_dialog = RasterSpeedDialog(lambda: context.config.raster_speed, self._map_canvases, self.window(),
                                               self.fast_draw, self.follow_speed, self.surround)
        self.raster_dialog.show()
        self.raster_dialog.raise_()
        return self.raster_dialog

    # ---- 概観 (overviews) and complex SAR images ------------------------------------------------------

    def _overviews_changed(self) -> None:
        if self.context is None:
            return
        overviews_io.configure_cache(self.context.config.overviews)
        local_copy_io.configure(self.context.config.local_copy)
        cog_io.queue.resampling = self.context.config.overviews.resampling
        if not self._overviews_ready:
            self._overviews_ready = True
            # Those added before the settings file was read (a project opened at start): its `location` and `scope` apply.
            ids = set(QgsProject.instance().mapLayers())
            waiting = [layer for layer_id, layer in self._overviews_waiting if layer_id in ids]
            self._overviews_waiting = []
            if waiting:
                self._raster_layers_added(waiting)

    def _overview_layers_added(self, layers) -> None:
        # (Opened in a task, or naming its CRS as a file read in one does: the CRS made in this thread, or it is lost with the task's.)
        for layer in layers:
            own_crs(layer)
        if not self._overviews_ready:
            self._overviews_waiting += [(layer.id(), layer) for layer in layers]
            return
        self._raster_layers_added(layers)

    def _complex_mode(self, layer):
        """How a complex SAR image is shown: the first imageRules entry for its file name with `complexImages`, else the settings file's."""
        config = self.context.config if self.context else None
        if config is None:
            return None
        path = overviews_io.local_path(layer)
        rule = image_rule_for(config.image_rules, path) if path and config.image_rules else None
        if rule is not None and rule.complex_images is not None:
            return rule.complex_images or None
        return config.complex_images

    def _raster_layers_added(self, layers) -> None:
        """
        Complex SAR images first get their amplitude VRT (`complexImages`), whose overviews are then built, not those of I and Q;
        images GDAL places in part are placed as their files say (placement_io) before they are copied or get pyramids.
        """
        layers = list(layers)
        complex_sar.layers_added(layers, self._complex_mode, self.iface.messageBar())
        # Images whose file says more about where they are than GDAL reads (tie points GDAL drops, an RPC model QGIS
        # does not use beside a north-up geotransform): read through a VRT placing them as the file says.
        placement_io.layers_added(layers, self.iface.messageBar())
        # Large images on network folders, however they were added, copied to this PC to be read there (`localCopy`).
        local_copy_io.queue.request(layers, self.iface.messageBar())
        # Those slow to draw made into a COG once shown, copied and with their pyramids (`localCopy.cog`); one made
        # before read at once (its pyramid is inside: none built for the image).
        if self.draw_watch is not None:
            self.draw_watch.watch(self._map_canvases())
        if self.layer_reach is not None:
            self.layer_reach.watch(self._map_canvases())
        cog_io.queue.request(layers, self.iface.messageBar())
        overviews_io.layers_added(layers, self.iface.messageBar())

    def _project_written(self, doc) -> None:
        try:
            local_copy_io.project_written(doc)
        except Exception as error:  # noqa: BLE001 (never keeps a project from being saved)
            QgsMessageLog.logMessage(tr("手元のコピーの画像をプロジェクトに元の場所で書き込み不可: {e}").format(e=error), LOG_TAG,
                                     Qgis.MessageLevel.Warning)

    def _layer_written(self, layer, element, doc) -> None:
        try:
            local_copy_io.layer_written(layer, element, doc)
        except Exception as error:  # noqa: BLE001 (never keeps a project from being saved)
            QgsMessageLog.logMessage(tr("手元のコピーの画像をプロジェクトに元の場所で書き込み不可: {e}").format(e=error), LOG_TAG,
                                     Qgis.MessageLevel.Warning)

    def unload(self) -> None:
        # GDAL as it was before the plugin (QGIS's options stay: they are QGIS's own defaults).
        raster_speed.revert_gdal()
        disconnect(self.context.configChanged, self._raster_speed_changed)
        if self.raster_dialog is not None:
            self.raster_dialog.close()
            delete_later(self.raster_dialog)
            self.raster_dialog = None
        # (Its drawings read the layers through the renderers below: they end first.)
        if self.surround is not None:
            self.surround.stop()
            delete_later(self.surround)
            self.surround = None
        # QGIS's own renderers back on the layers (the plugin's code goes with it).
        if self.fast_draw is not None:
            self.fast_draw.stop()
            delete_later(self.fast_draw)
            self.fast_draw = None
        if self.warp_draw is not None:
            from ..qgis_io.overview_repair import repair
            disconnect(repair.switching, self.warp_draw.let_go)
            self.warp_draw.stop()
            delete_later(self.warp_draw)
            self.warp_draw = None
        if self.smooth_read is not None:
            from ..qgis_io.overview_repair import repair
            disconnect(repair.switching, self.smooth_read.let_go)
            self.smooth_read.stop()
            delete_later(self.smooth_read)
            self.smooth_read = None
        if self.reconnect is not None:
            from ..qgis_io.overview_repair import repair
            disconnect(repair.switching, self.reconnect.let_go)
            self.reconnect.stop()
            delete_later(self.reconnect)
            self.reconnect = None
        # (The catalog's image layers left are drawn by QGIS from here on.)
        image_draw.set_on(False, False)
        image_draw.stop()
        disconnect(QgsProject.instance().layersAdded, self._overview_layers_added)
        disconnect(QgsProject.instance().writeProject, self._project_written)
        disconnect(QgsProject.instance().writeMapLayer, self._layer_written)
        if self.draw_watch is not None:
            self.draw_watch.stop()
            delete_later(self.draw_watch)
            self.draw_watch = None
        if self.draw_threads is not None:
            self.draw_threads.stop()
            delete_later(self.draw_threads)
            self.draw_threads = None
        if self.layer_reach is not None:
            self.layer_reach.stop()
            delete_later(self.layer_reach)
            self.layer_reach = None
