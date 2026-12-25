"""
Where an image's file lies on the map when QGIS opens it, without opening it as a layer: the 表示
parts of the dashboards (画像を見る, 対象物の流れ: core/dash_views) read the file there, so a record
made on the page's image is where one made on the map would be.

What moves a file when it is opened, in the order the plugin does it: 画像の置き直し (placement_io:
its VRT, the same one its layer reads) and the クイック幾何補正 kept for it (geo_fix_keeper: the table
`imageCorrections`, else this PC's file; the DEM read as for a layer). 位置ずらし is a layer's own,
kept nowhere else: ui/dash_views_web.py gives an image open now as its layer shows it.

Any thread but the main one (the page's server's): GDAL and the network only, no layer.
"""
from __future__ import annotations

import shutil
import tempfile
import threading
import weakref

from ..core.geo_fix import load_fixes, newest_for
from . import geo_fix_io, placement_io
from .geo_fix_keeper import LocalFixes, dem_over, image_box

#: Corrections made ready are kept (the oldest forgotten first).
KEPT = 64


class PlacedFiles:
    """The files' places as the settings file and the corrections kept now say (`context`: the plugin's)."""

    def __init__(self, context):
        self.context = context
        self._lock = threading.Lock()
        #: (path, the correction as kept) → (the warped VRT, the RPC VRT, GDAL's options).
        self._built: dict = {}
        #: The corrected images' VRTs (this run of QGIS only; a layer's own are in the profile).
        self._folder = ""

    def placed(self, image_id: str, path: str, file: str) -> tuple[str, str, str, tuple]:
        """
        (what GDAL opens, a note for the page, the corrected image's RPC VRT, GDAL's options for it) of an image's file
        (`path`: as GDAL opens it; `file`: its name as the records know it).
        """
        path = self._replaced(path)
        try:
            fix = newest_for(self._fixes(image_id), image_id, file) if image_id else None
        except Exception as error:  # noqa: BLE001 (shown as the file places it, and why said)
            return path, f"クイック幾何補正の読み込みに失敗（{error}）。ファイルの位置情報どおりに表示", "", ()
        if fix is None:
            return path, "", "", ()
        try:
            shown, model, options = self._corrected(path, fix)
        except Exception as error:  # noqa: BLE001 (the DEM not read, the model not fitted)
            return path, f"クイック幾何補正を適用不可（{error}）。ファイルの位置情報どおりに表示", "", ()
        return shown, "保存されたクイック幾何補正を反映", model, options

    def uncorrected(self, path: str) -> str:
        """What GDAL opens for the file with no クイック幾何補正: as its own georeferencing places it."""
        return self._replaced(path)

    def _replaced(self, path: str) -> str:
        """The placing VRT of a file whose georeferencing GDAL reads in part, else the file."""
        decision = placement_io.decide_path(path)
        if decision is None:
            return path
        try:
            return placement_io.vrt_for(path, decision)
        except (OSError, RuntimeError):
            return path

    def _fixes(self, image_id: str) -> list:
        source = getattr(self.context.config, "image_corrections", None)
        return LocalFixes().load([image_id]) if source is None else load_fixes(self.context.esri(), source, [image_id], None)

    def _corrected(self, path: str, fix) -> tuple[str, str, tuple]:
        key = (path, fix.to_json())
        with self._lock:
            had = self._built.get(key)
        if had is not None:
            return had
        dem = getattr(self.context.config, "dem", None)
        height = dem_over(self.context, image_box(path)) if fix.terrain else ""
        built = geo_fix_io.build(path, fix, height, dem.geoid_height if dem is not None else 0.0, folder=self._place())
        made = (built.path, built.rpc_path, geo_fix_io.model_options(built.options))
        with self._lock:
            self._built[key] = made
            while len(self._built) > KEPT:
                self._built.pop(next(iter(self._built)))
        return made

    def _place(self) -> str:
        with self._lock:
            if not self._folder:
                self._folder = tempfile.mkdtemp(prefix="mikage-geofix-")
                weakref.finalize(self, shutil.rmtree, self._folder, True)
            return self._folder
