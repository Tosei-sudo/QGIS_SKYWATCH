"""
「クリーニング（光学）」 of 画像補正 (tsudo, 2026-12-27: 「ノイズ除去やいろいろな手法で衛星画像の見え方をよくする機能」
「光学だけ使える感じで実装しようか」): on or off, how strong, 仕上げ, and a button that shows the image without it
while it is held down. What it does: core/enhance/cleaning.py; the drawing: qgis_io/cleaning.py.

Only for optical images: the network never saw a radar's speckle or a thermal image, and would make things up there.
An image known to be of another kind (its センサー in the catalog, by the names and the satellite catalogs as the icons of
the footprints; a complex SAR image; a SAR product's own metadata, read when クリーニング is turned on) cannot have it. An
image nothing is known of can.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional

from qgis.core import QgsCoordinateTransform, QgsProject, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import QCheckBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from ..core.catalog.api import sensor_kind
from ..core.obs.api import alert_load_satellite_rows
from ..core.plan.api import NO_NAMES, kinds
from ..qgis_io import cleaning, complex_sar, lagrange
from ..qgis_io import enhance_renderer as er
from ..qgis_io.map_view_io import file_directions
from ..qgis_io.obs_images import SATELLITE
from ..qgis_io.tasks import run_task

TITLE = "クリーニング（光学）"


class CleaningBox(QGroupBox):
    """The controls; `layers()`: those the dock works on; `record_of(layer)`: its catalog record and catalog, or None."""

    #: The person changed something here.
    changed = pyqtSignal()
    #: What it shows changed (the toolbar's copy follows).
    shown = pyqtSignal()

    def __init__(self, context, canvas, layers: Callable[[], list], record_of: Callable, warn: Callable[[str], None],
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setTitle(self.tr(TITLE))
        self.context, self.canvas, self.layers, self.record_of, self.warn = context, canvas, layers, record_of, warn
        self._quiet = False
        self._offered = True
        #: The satellite catalogs' rows and other names, for the kind of a センサー; the settings file they are of.
        self._rows, self._names, self._rows_of = [], NO_NAMES, None
        #: Layers whose file said it is a radar's: their ids.
        self._radar: set = set()
        #: The layers shown without クリーニング while the button is held down.
        self._held: list = []

        v = QVBoxLayout(self)
        self.on = QCheckBox(self.tr("オン"))
        self.on.setToolTip(self.tr("ノイズとぼけを抑え、細かいところを見やすく表示（画像のファイルと画素の値は元のまま）。"
                                   "等倍以上に拡大した表示で働く"))
        self.on.toggled.connect(self._toggled)
        self.finish = QCheckBox(self.tr("仕上げ"))
        self.finish.setToolTip(self.tr("明暗の差と色を少し強める"))
        self.finish.setChecked(True)
        self.finish.toggled.connect(self._changed)
        row = QHBoxLayout()
        row.addWidget(self.on)
        row.addWidget(self.finish)
        row.addStretch(1)
        v.addLayout(row)
        row = QHBoxLayout()
        self.strength_label = QLabel(self.tr("強さ"))
        row.addWidget(self.strength_label)
        self.strength = QSlider(Qt.Orientation.Horizontal)
        self.strength.setRange(0, 100)
        self.strength.setPageStep(10)
        self.strength.setValue(100)
        self.strength.valueChanged.connect(self._strength_moved)
        row.addWidget(self.strength, 1)
        self.strength_value = QLabel("100 %")
        self.strength_value.setMinimumWidth(self.strength_value.sizeHint().width())
        self.strength_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.strength_value)
        v.addLayout(row)
        self.before = QPushButton(self.tr("クリーニング前（押している間）"))
        self.before.pressed.connect(self.hold)
        self.before.released.connect(self.release)
        v.addWidget(self.before)
        self.note = QLabel()
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        self.canvas.mapCanvasRefreshed.connect(self.show_note)
        self.context.configChanged.connect(self._config_read)
        self.show_target()

    def close_down(self) -> None:
        self.release()
        try:
            self.canvas.mapCanvasRefreshed.disconnect(self.show_note)
            self.context.configChanged.disconnect(self._config_read)
        except (TypeError, RuntimeError):
            pass

    def _config_read(self) -> None:
        """The settings file was read again (once every part has taken it)."""
        QTimer.singleShot(0, lambda: None if sip.isdeleted(self) else self.show_target())

    # ---- the choice ----

    def options(self) -> Optional[dict]:
        """`EnhanceSettings.clean` as chosen here; None when off."""
        if not self.on.isChecked() or not self.on.isEnabled():
            return None
        return {"strength": self.strength.value() / 100, "finish": self.finish.isChecked()}

    def options_for(self, layer) -> Optional[dict]:
        """…for one of the layers: None for one it is not for."""
        return self.options() if not self.other_kind(layer) else None

    def set_options(self, options: Optional[dict]) -> None:
        """Shows a layer's choice (nothing is drawn by it); the strength and 仕上げ stay as they are when it is off."""
        self._quiet = True
        try:
            self.on.setChecked(options is not None and self.on.isEnabled())
            if options is not None:
                self.strength.setValue(round(options["strength"] * 100))
                self.finish.setChecked(options["finish"])
        finally:
            self._quiet = False
        self._enable()

    def reset(self) -> None:
        self._quiet = True
        try:
            self.on.setChecked(False)
            self.strength.setValue(100)
            self.finish.setChecked(True)
        finally:
            self._quiet = False
        self._enable()

    def _toggled(self, on: bool) -> None:
        if self._quiet:
            return
        if on and not self._can():
            self._quiet = True
            self.on.setChecked(False)
            self._quiet = False
            self.show_target()
            return
        self._changed()

    def _can(self) -> bool:
        """Whether it can be turned on: ONNX Runtime is there, and the files do not say they are a radar's."""
        try:
            cleaning.check()
        except Exception as error:  # noqa: BLE001 (no ONNX Runtime: said how to get it)
            self.warn(str(error))
            return False
        cleaning.again()
        for layer in self.layers():
            if not self.other_kind(layer) and file_directions(layer).get("radar"):
                self._radar.add(layer.id())
        if any(not self.other_kind(layer) for layer in self.layers()):
            return True
        self.warn(self._other_text())
        return False

    def _strength_moved(self, value: int) -> None:
        self.strength_value.setText(f"{value} %")
        self._changed()

    def _changed(self, *_args) -> None:
        if self._quiet:
            return
        self._enable()
        self.changed.emit()

    # ---- the layers ----

    def show_target(self) -> None:
        """The layers the dock works on changed: whether they can have it, and the note."""
        self.release()
        layers = self.layers()
        self._radar &= set(QgsProject.instance().mapLayers())
        for layer in layers:
            r = er.enhance_renderer(layer)
            if r is not None and r.settings.clean is not None and self.other_kind(layer):
                er.apply(layer, replace(r.settings, clean=None))  # (its kind is known only now)
        self.on.setEnabled(any(not self.other_kind(layer) for layer in layers))
        if self._offered != cleaning.ON:  # (the settings file's `rasterSpeed.cleaning`)
            self._offered = cleaning.ON
            self.setVisible(self._offered)
        self._enable()
        self._read_kinds(layers)

    def other_kind(self, layer) -> str:
        """The kind of an image known not to be optical (「SAR」「IR」); "" for an optical one and one nothing is known of."""
        sar = kinds().radar.name if kinds().radar is not None else "SAR"
        if layer.id() in self._radar or complex_sar.source_of(layer):
            return sar
        name = kinds().named(sensor_kind(self._sensor(layer), self._rows, self._names))
        return "" if name is None or name is kinds().other else name.name

    def _sensor(self, layer) -> str:
        found = self.record_of(layer)
        return str((found[0].sensor if found is not None else None) or layer.customProperty(SATELLITE) or "")

    def _read_kinds(self, layers: list) -> None:
        """The satellite catalogs read in the background once, for an image whose センサー alone does not tell its kind."""
        config = self.context.config
        catalogs = list(getattr(config, "satellite_catalogs", None) or [])
        if self._rows_of is config or not catalogs or not any(self._sensor(layer) for layer in layers):
            return
        self._rows_of = config

        def work(task):
            client = self.context.esri()
            return alert_load_satellite_rows(client, catalogs, task.isCanceled)[0], self.context.satellite_names(client, task.isCanceled)

        def done(found) -> None:
            if sip.isdeleted(self) or self._rows_of is not config:
                return
            self._rows, self._names = found
            self.show_target()

        run_task(self.tr("衛星の種別の取得"), work, done, lambda _message: None)

    # ---- without it, while the button is held ----

    def hold(self) -> None:
        self._show_before([layer for layer in self.layers() if er.enhance_renderer(layer) is not None])

    def release(self) -> None:
        self._show_before([])

    def _show_before(self, layers: list) -> None:
        held, self._held = self._held, layers
        for layer, before in [*((layer, False) for layer in held), *((layer, True) for layer in layers)]:
            if sip.isdeleted(layer) or er.enhance_renderer(layer) is None:
                continue
            er.enhance_renderer(layer).state.before = before
            layer.triggerRepaint()

    # ---- what it says ----

    def _enable(self) -> None:
        usable, on = self.on.isEnabled(), self.on.isChecked() and self.on.isEnabled()
        for w in (self.finish, self.strength_label, self.strength, self.strength_value):
            w.setEnabled(usable)
        self.before.setEnabled(on)
        self.show_note()
        self.shown.emit()

    def _other_text(self) -> str:
        names = "・".join(dict.fromkeys(self.other_kind(layer) for layer in self.layers()))
        return self.tr("{kind} の画像では使用不可（光学の画像用）").format(kind=names)

    def show_note(self, *_args) -> None:
        self.note.setText(self._note())
        self.note.setVisible(bool(self.note.text()))

    def _note(self) -> str:
        layers = [layer for layer in self.layers() if not sip.isdeleted(layer)]
        if not layers:
            return ""
        others = [layer for layer in layers if self.other_kind(layer)]
        if len(others) == len(layers):
            return self._other_text()
        if self.options() is None:
            return ""
        lines = []
        if others:
            lines.append(self.tr("光学でない {n} 枚には適用なし").format(n=len(others)))
        ran, failure = cleaning.status()
        first = next(layer for layer in layers if layer not in others)
        renderer = er.enhance_renderer(first)
        larger = self.enlargement(first)
        if failure:
            lines.append(self.tr("元の画像を表示中: {why}").format(why=failure))
        elif renderer is not None and renderer.settings.classes:
            lines.append(self.tr("値の色分け中は休止"))
        elif renderer is not None and renderer.state.pan is not None:
            lines.append(self.tr("クイックパンシャープン中は休止"))
        elif larger is not None and larger < cleaning.FROM:
            lines.append(self.tr("今の縮尺では休止。あと {n} 倍ほど拡大すると働く").format(n=f"{cleaning.FROM / larger:.1f}"))
        elif ran:
            lines.append(self.tr("計算: {where}").format(where=ran))
        return "\n".join(lines)

    def enlargement(self, layer) -> Optional[float]:
        """How many screen pixels a pixel of the image takes in the middle of the map; None when it cannot be told."""
        settings = self.canvas.mapSettings()
        middle, side = settings.visibleExtent().center(), 50 * settings.mapUnitsPerPixel()
        if not side > 0:
            return None
        area = QgsRectangle(middle.x() - side, middle.y() - side, middle.x() + side, middle.y() + side)
        try:
            area = QgsCoordinateTransform(settings.destinationCrs(), layer.crs(), QgsProject.instance()).transformBoundingBox(area)
        except Exception:  # noqa: BLE001 (no transform there)
            return None
        pixels = round(100 * max(1.0, self.canvas.devicePixelRatioF()))
        larger = lagrange.enlargement(layer.dataProvider(), area, pixels, pixels)
        return min(larger) if larger is not None else None
