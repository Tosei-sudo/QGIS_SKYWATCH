"""
壊れたピラミッドの点検と作り直し (tsudo 2026-12-13: 「オーバービューファイルが
破損している場合に、引きで画像が表示されず、観測記録も当然ノーデータなので
出ない…見分けられない？」 → card 「自動で直す」; the check: overview_check.py).

When a local image is added to QGIS (the image catalog, Add Layer, a project
read, its copy on this PC), its pyramid is checked in a task of its own
(hidden, one image at a time, a few hundredths of a second), unless the
settings file's `overviews.check` is false. What was found is kept per file
(its size and time, and those of the .ovr beside it) while QGIS runs: an
image added again is not read again.

A broken pyramid:

- is no longer used by the image's layers, at once: they read the image with
  GDAL's open option OVERVIEW_LEVEL=NONE (style, correction and CRS kept),
  so it shows zoomed out too (more slowly), and 観測記録's 画像の欠け reads
  the image itself. Their colours' stretch, which QGIS computed from the
  broken pyramid when the layer was made (NaN: nothing drawn even zoomed in),
  is set again from the image's own values (overview_check.sample): GDAL's
  approximate statistics would read the broken pyramid even then. The layer
  keeps why in a custom property (PROPERTY).
- is built again when it can be (`overviews` building on): an .ovr beside the
  image in a folder that can be written is replaced once the new one is
  finished (built aside as always, so a half-made one is never read); one in
  the cache or temporary folder gets a new one where `location` says. Then
  the image is checked again, its layers read it with the new pyramid, the
  statistics GDAL kept from the broken one in its .aux.xml are cleared (QGIS
  would draw everyone's layers of it with them), and the stretch is set again.
- is built again on this PC when it cannot be replaced there (tsudo
  2026-12-15: 「上書きはしないけどローカルでそっちを使うってできないの？」):
  the .ovr in use (Windows cannot replace a file open on another PC), an
  .ovr beside the image in a folder that cannot be written, the levels
  inside the image file (never written). The new pyramid goes in a folder
  of its own (`pyramids/<16 letters of the image's place>` in the cache
  folder, or this QGIS's temporary folder with `location` "temp"), beside a
  VRT of the image under the image's own name, which reads the image without
  its pyramid (GDAL finds `<name>.ovr` beside the VRT as beside any image);
  its layers read that VRT, and are known by the image (local_original:
  観測記録, the history, a project saved). The next time the image is opened
  it is read so at once; one in use is tried again then (the pyramid made
  here put in its place), and once it is fine its layers read the image again.
- is not built again when building is turned off (`overviews` false), or
  when it failed: its layers go on reading the image without it; the
  message bar says why (E512), the log what was broken.

A layer saved in a project while it read its image without the pyramid is
checked again when the project is read, and reads it with its pyramid again
when that is fine by then.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional, Sequence

from qgis.core import (
    Qgis, QgsDataProvider, QgsMessageLog, QgsProject, QgsProviderRegistry, QgsRasterLayer, QgsRasterMinMaxOrigin,
)
from qgis.PyQt.QtCore import QObject, pyqtSignal
from osgeo import gdal

from ..core import errors
from ..core.overviews import OverviewOptions, long_path
from . import overview_check
from .layer_crs import own_crs
from .overview_check import BESIDE, ELSEWHERE, INSIDE, Verdict
from .tasks import LOG_TAG, FunctionTask, abandon, run_task

TITLE = "ピラミッド"
#: GDAL's open option that reads an image without its pyramid.
NO_PYRAMID = "OVERVIEW_LEVEL=NONE"
#: On a layer reading its image without the pyramid: why (the check's reason).
PROPERTY = "mikage/brokenPyramid"
#: What E512 says after the image's name when the pyramid is not built again.
BUILDING_OFF = "ピラミッドの自動作成がオフ（overviews）のため作り直し不可（管理者に .ovr の削除か作り直しを依頼）"
#: Why a pyramid was built on this PC (overviews_io's Outcome.why), and what the message bar says of it.
LOCAL_IN_USE, LOCAL_READ_ONLY, LOCAL_INSIDE = "in-use", "read-only", "inside"
IN_USE = "他の PC で開いていて置き換え不可。次に開いたときに置き換えを再試行"
READ_ONLY = "フォルダへの書き込みが不可のため。元の .ovr は変更なし"
INSIDE_FILE = "画像ファイル内のピラミッドのため。画像本体は変更なし"
LOCAL_WHY = {LOCAL_IN_USE: IN_USE, LOCAL_READ_ONLY: READ_ONLY, LOCAL_INSIDE: INSIDE_FILE}
#: The folder of the pyramids built on this PC (in the cache folder, or this QGIS's temporary one), and the file
#: written last in each of theirs: the image's place, size and time, the VRT's name, why.
LOCAL_FOLDER = "pyramids"
LOCAL_META = "mikage-pyramid.json"


def _log(text: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(f"{TITLE}: {text}", LOG_TAG, level, notifyUser=False)


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _image_of(path: str) -> str:
    """The image a layer is known by: the one on the share for a copy on this PC (localCopy), else the file itself."""
    from .local_copy_io import original_of

    return original_of(path) or path


def file_state(path: str) -> Optional[tuple]:
    """The image's file as it is now (size, time) and the .ovr beside it: what was found is kept for this."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    ovr = overview_check.beside_ovr(path)
    try:
        o = os.stat(ovr) if ovr else None
    except OSError:
        o = None
    return (_key(path), st.st_size, st.st_mtime_ns, _key(ovr) if ovr else "",
            o.st_size if o else -1, o.st_mtime_ns if o else 0)


def ovr_state(ovr: str) -> tuple:
    """An .ovr's size and time ((-1, 0) when gone): one replaced meanwhile by someone else is not replaced again."""
    try:
        st = os.stat(ovr)
    except OSError:
        return (-1, 0)
    return (st.st_size, st.st_mtime_ns)


def without_pyramid(layer: QgsRasterLayer) -> bool:
    """Whether the layer reads its image without the pyramid (NO_PYRAMID in its source)."""
    if layer.providerType() != "gdal":
        return False
    parts = QgsProviderRegistry.instance().decodeUri("gdal", layer.source())
    return NO_PYRAMID in [str(o).upper() for o in (parts.get("openOptions") or [])]


def source_for(layer: QgsRasterLayer, without: bool) -> str:
    """The layer's source reading its image with (False) or without (True) the pyramid; its other open options kept."""
    registry = QgsProviderRegistry.instance()
    parts = dict(registry.decodeUri("gdal", layer.source()))
    options = [str(o) for o in (parts.get("openOptions") or []) if str(o).upper() != NO_PYRAMID]
    if without:
        options.append(NO_PYRAMID)
    clean = {"path": parts.get("path") or ""}
    if options:
        clean["openOptions"] = options
    return registry.encodeUri("gdal", clean)


def layers_of(path: str, project: Optional[QgsProject] = None) -> list[QgsRasterLayer]:
    """The project's layers reading an image (with or without its pyramid, or through one built on this PC)."""
    from .overviews_io import local_path

    project = project or QgsProject.instance()
    key = _key(path)
    out = []
    for layer in project.mapLayers().values():
        p = local_path(layer)
        if not p:
            continue
        original = local_original(p)
        if _key(p) == key or (original and _key(original) == key):
            out.append(layer)
    return out


def reads_local(layer: QgsRasterLayer) -> str:
    """The VRT of a pyramid built on this PC the layer reads, "" when it reads its image itself."""
    from .overviews_io import local_path

    p = local_path(layer)
    return p if p and local_original(p) else ""


def switch(layer: QgsRasterLayer, without: bool) -> bool:
    """The layer reads its image without (or with) its pyramid (_point). Whether it did."""
    if without_pyramid(layer) == without:
        return False
    return _point(layer, source_for(layer, without))


def _point(layer: QgsRasterLayer, source: str) -> bool:
    """
    The layer reads `source`: style, CRS and correction kept (as 手元のコピー
    does; the correction's statistics are read again, those from the broken
    pyramid being wrong); back on what it read when that cannot be opened.
    Whether it did.
    """
    from . import enhance_renderer as er
    from .raster_reader import give_no_data, no_data_of

    crs, no_data = layer.crs(), no_data_of(layer.dataProvider())
    corrected = er.enhance_renderer(layer)
    view = corrected.state.view if corrected is not None else None
    options = QgsDataProvider.ProviderOptions()
    options.transformContext = QgsProject.instance().transformContext()
    before = layer.source()
    layer.setDataSource(source, layer.name(), "gdal", options)
    if not layer.isValid():
        layer.setDataSource(before, layer.name(), "gdal", options)
        own_crs(layer)
        give_no_data(layer.dataProvider(), no_data)
        _log(f"レイヤー「{layer.name()}」の読み方を切り替え不可（{layer.error().summary() if layer.error() else '理由不明'}）",
             Qgis.MessageLevel.Warning)
        return False
    if crs.isValid() and layer.crs() != crs:
        layer.setCrs(crs)
    own_crs(layer)
    give_no_data(layer.dataProvider(), no_data)
    if layer.customProperty(er.PROPERTY):
        er.restore_layer(layer, None)
        er.set_view(layer, view)  # (DRA's: told again only as the map moves)
    layer.triggerRepaint()
    return True


def _pairs(renderer) -> list:
    """The renderer's (band, contrast enhancement) pairs: QGIS's colour and gray renderers only."""
    kind = renderer.type() if renderer is not None else ""
    if kind == "multibandcolor":
        return [(renderer.redBand(), renderer.redContrastEnhancement()), (renderer.greenBand(), renderer.greenContrastEnhancement()),
                (renderer.blueBand(), renderer.blueContrastEnhancement())]
    if kind == "singlebandgray":
        return [(renderer.grayBand(), renderer.contrastEnhancement())]
    return []


def stretch_from(layer: QgsRasterLayer, samples: dict) -> bool:
    """
    The layer's colours' stretch set from the image's own values
    (overview_check.sample), as its renderer's limits say (最小・最大,
    累積カウント, 標準偏差); one set by hand is left. Whether it was set.
    """
    renderer = layer.renderer()
    pairs = [(b, ce) for b, ce in _pairs(renderer) if ce is not None and b in samples]
    if not pairs:
        return False
    origin = renderer.minMaxOrigin()
    limits = origin.limits()
    if limits == QgsRasterMinMaxOrigin.Limits.None_:
        return False
    for band, ce in pairs:
        s = samples[band]
        if limits == QgsRasterMinMaxOrigin.Limits.MinMax:
            low, high = s.at(0.0), s.at(1.0)
        elif limits == QgsRasterMinMaxOrigin.Limits.StdDev:
            k = origin.stdDevFactor()
            low, high = s.mean - k * s.std, s.mean + k * s.std
        else:
            low, high = s.at(origin.cumulativeCutLower()), s.at(origin.cumulativeCutUpper())
        if high <= low:
            high = low + 1.0
        ce.setMinimumValue(low)
        ce.setMaximumValue(high)
    layer.triggerRepaint()
    return True


def stretch_again(layer: QgsRasterLayer) -> bool:
    """The layer's colours' stretch computed again by QGIS, over the whole image (its pyramid fine now)."""
    renderer = layer.renderer()
    pairs = [(b, ce) for b, ce in _pairs(renderer) if ce is not None]
    if not pairs or renderer.minMaxOrigin().limits() == QgsRasterMinMaxOrigin.Limits.None_:
        return False
    if renderer.minMaxOrigin().extent() != QgsRasterMinMaxOrigin.Extent.WholeRaster:
        return False  # 現在の表示範囲: QGIS computes it as the map is drawn
    layer.setContrastEnhancement(pairs[0][1].contrastEnhancementAlgorithm(), renderer.minMaxOrigin().limits())
    layer.triggerRepaint()
    return True


def clear_statistics(path: str) -> bool:
    """The statistics GDAL kept for an image in its .aux.xml (beside it, or in the cache folder) removed; whether it could."""
    try:
        ds = gdal.Open(path, gdal.GA_ReadOnly)
        if ds is None:
            return False
        ds.ClearStatistics()
        ds = None
        return True
    except (RuntimeError, AttributeError):
        return False


# ---- pyramids built on this PC ------------------------------------------------------------------------

_locals: dict = {}
_locals_lock = threading.Lock()


def _remember(vrt: str, original: str) -> None:
    with _locals_lock:
        _locals[_key(vrt)] = original


def local_roots(options: OverviewOptions) -> list[str]:
    """Where the pyramids built on this PC are: the cache folder's, this QGIS's temporary folder's."""
    from . import overviews_io

    roots = []
    cache = overviews_io.cache_folder()
    if cache:
        roots.append(os.path.join(cache, LOCAL_FOLDER))
    try:
        roots.append(os.path.join(overviews_io.temp_folder(options, make=False), LOCAL_FOLDER))
    except OSError:
        pass
    return roots


def local_root(options: OverviewOptions) -> str:
    """Where a new one goes: this QGIS's temporary folder with `location` "temp" (or without a cache folder), else the cache folder."""
    from . import overviews_io

    cache = overviews_io.cache_folder()
    if options.location != "temp" and cache:
        return os.path.join(cache, LOCAL_FOLDER)
    return os.path.join(overviews_io.temp_folder(options), LOCAL_FOLDER)


def _local_name(path: str) -> str:
    return hashlib.sha1(_key(path).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def fresh_local_folder(path: str, options: OverviewOptions) -> str:
    """
    A new empty folder for an image's pyramid built on this PC: `<name>`, or
    `<name>-2`… (an older one may be read now: it is removed once unused).
    """
    root = local_root(options)
    os.makedirs(root, exist_ok=True)
    name = _local_name(path)
    for i in range(1, 100):
        folder = os.path.join(root, name if i == 1 else f"{name}-{i}")
        try:
            os.mkdir(folder)
            return folder
        except FileExistsError:
            continue
    raise OSError(f"手元のピラミッドのフォルダを作成不可（{root}）")


def write_local_meta(folder: str, path: str, image: str, why: str) -> None:
    """The folder's LOCAL_META, written last (a folder without it is never used)."""
    st = os.stat(path)
    data = {"source": path, "size": st.st_size, "mtime": st.st_mtime, "image": image, "why": why, "made": time.time()}
    part = os.path.join(folder, LOCAL_META + ".part")
    with open(part, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(part, os.path.join(folder, LOCAL_META))


def _read_local(folder: str) -> Optional[dict]:
    try:
        with open(os.path.join(folder, LOCAL_META), encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        data["size"], data["mtime"], data["made"] = int(data["size"]), float(data["mtime"]), float(data.get("made", 0))
        if not isinstance(data.get("source"), str) or not isinstance(data.get("image"), str) or not data["image"]:
            return None
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def local_original(path: str) -> Optional[str]:
    """The image a pyramid built on this PC is read for (its VRT's path given), None for any other file."""
    if not path:
        return None
    key = _key(path)
    with _locals_lock:
        known = _locals.get(key)
    if known:
        return known
    folder = os.path.dirname(key)
    if os.path.basename(os.path.dirname(folder)) != os.path.normcase(LOCAL_FOLDER):
        return None
    meta = _read_local(os.path.dirname(os.path.abspath(path)))
    if meta is None or _key(os.path.join(os.path.dirname(os.path.abspath(path)), meta["image"])) != key:
        return None
    _remember(path, meta["source"])
    return meta["source"]


def find_local(path: str, options: OverviewOptions) -> str:
    """The VRT of a pyramid built on this PC before for the image as it is now (size and time), "" when none."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    name = _local_name(path)
    best = None
    for root in local_roots(options):
        try:
            entries = [e for e in os.scandir(root) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for entry in entries:
            if entry.name != name and not (entry.name.startswith(name + "-") and entry.name[len(name) + 1:].isdigit()):
                continue
            meta = _read_local(entry.path)
            if meta is None or _key(meta["source"]) != _key(path):
                continue
            if meta["size"] != st.st_size or abs(meta["mtime"] - st.st_mtime) >= 2.0:
                continue
            vrt = os.path.join(entry.path, meta["image"])
            if not (os.path.isfile(vrt) and os.path.isfile(vrt + ".ovr")):
                continue
            if best is None or meta["made"] > best[0]:
                best = (meta["made"], vrt)
    if best is None:
        return ""
    _remember(best[1], path)
    return best[1]


def drop_local(vrt: str) -> bool:
    """A pyramid built on this PC removed (its folder, LOCAL_META first); whether it is gone (Windows: one still open stays)."""
    folder = os.path.dirname(os.path.abspath(vrt))
    if os.path.basename(os.path.dirname(folder)) != LOCAL_FOLDER:
        return False
    try:
        os.remove(os.path.join(folder, LOCAL_META))
    except FileNotFoundError:
        pass
    except OSError:
        return False
    shutil.rmtree(folder, ignore_errors=True)
    with _locals_lock:
        _locals.pop(_key(vrt), None)
    return not os.path.exists(folder)


@dataclass
class Found:
    """What was found for an image's file (as file_state)."""

    verdict: Verdict
    #: The image's own values (overview_check.sample): its layers' stretch while the pyramid is not used.
    samples: dict = field(default_factory=dict)
    #: The message bar said so (once per file).
    told: bool = False
    #: Being built again.
    rebuilding: bool = False
    #: Why it is not built again ("" when it is, or when fine).
    cannot: str = ""
    #: The VRT of the pyramid built on this PC its layers read ("" none).
    local: str = ""


class PyramidRepair(QObject):
    """The images' pyramids checked one at a time, and what follows when one is broken (module)."""

    #: Layer ids about to read their image another way (also from its copy or COG: read_another_way): what holds their
    #: files lets go (Windows cannot replace an open .ovr, nor delete a copy still open).
    switching = pyqtSignal(list)
    #: Layer ids now reading their image another way (観測記録 reads its gaps again).
    switched = pyqtSignal(list)

    def __init__(self) -> None:
        super().__init__()
        self._found: dict = {}
        self._waiting: list = []
        self._task: Optional[FunctionTask] = None
        self._current: Optional[str] = None
        self.message_bar = None
        #: Called with (path, Found) after each check (tests).
        self.finished: Optional[Callable] = None
        #: The images whose pyramid is being built again (key → `overviews`), and those just built again (checked next).
        self._rebuilding: dict = {}
        self._rebuilt: set = set()
        #: Broken .ovr of the cache or temporary folder replaced by a new one (another name): removed once unused.
        self._stale: set = set()

    # ---- asked for -------------------------------------------------------------------------------

    def pending(self) -> list[str]:
        return ([self._current] if self._current else []) + [p for p, _o, _f in self._waiting]

    def request(self, layers: Sequence, options: OverviewOptions, message_bar=None, force: bool = False) -> list[str]:
        """
        The local images of `layers` checked (unless `overviews.check` is
        false); an image already checked as it is now is not read again, its
        new layers only follow what was found. The paths queued.
        """
        from .overviews_io import local_path

        if not options.check:
            # Layers saved without their pyramid read it again: nothing says it is still broken.
            for layer in layers:
                if isinstance(layer, QgsRasterLayer) and without_pyramid(layer):
                    switch(layer, False)
            return []
        if message_bar is not None:
            self.message_bar = message_bar
        known = {_key(p) for p in self.pending()}
        queued = []
        for layer in layers:
            path = local_path(layer)
            if not path:
                continue
            # A layer reading a pyramid built on this PC (a copy of such a layer): its image's.
            path = local_original(path) or path
            state = file_state(path)
            found = self._found.get(state) if state else None
            if found is not None and not force:
                self._follow(path, found)
                continue
            if _key(path) in known:
                continue
            known.add(_key(path))
            self._waiting.append((path, options, force))
            queued.append(path)
        self._next()
        return queued

    def found(self, path: str) -> Optional[Found]:
        """What was found for an image as its file is now (None: not checked)."""
        state = file_state(path)
        return self._found.get(state) if state else None

    def broken(self, path: str) -> bool:
        """Whether the image's pyramid was found broken (as its file is now)."""
        found = self.found(path)
        return found is not None and not found.verdict.ok

    def cancel_all(self) -> None:
        """Stops all (the plugin is unloaded)."""
        self._waiting.clear()
        # Its answer dropped: the queue starts afresh now (a late answer was taken as the next task's).
        abandon(self._task)
        self._task, self._current = None, None
        self.message_bar = None
        self._rebuilding.clear()
        self._rebuilt.clear()

    def forget(self) -> None:
        """What was found forgotten (tests)."""
        self._found.clear()
        self._rebuilding.clear()
        self._rebuilt.clear()

    # ---- the checks ------------------------------------------------------------------------------

    def checking(self) -> Optional[str]:
        """The image being checked now (read by this QGIS: a copy of it is not deleted then)."""
        return self._current

    def _next(self) -> None:
        if self._task is not None:
            return
        while self._waiting and not os.path.exists(self._waiting[0][0]):
            # Gone meanwhile (a copy on this PC deleted once no layer read it): nothing to check.
            _log(f"{self._waiting.pop(0)[0]} はすでにないため未点検")
        if not self._waiting:
            return
        path, options, _force = self._waiting.pop(0)
        self._current = path
        state = file_state(path)

        def work(task: FunctionTask):
            verdict = overview_check.check(path)
            samples = overview_check.sample(path) if not verdict.ok else {}
            return verdict, samples

        self._task = run_task(f"ピラミッドの点検（{os.path.basename(path)}）", work,
                              lambda result: self._checked(path, options, state, result),
                              lambda error: self._checked(path, options, state, None, error), hidden=True, made_again=True)

    def _checked(self, path: str, options: OverviewOptions, state, result, error: Optional[str] = None) -> None:
        self._current, self._task = None, None
        try:
            if result is None:
                if error and error != "取消":
                    _log(f"{os.path.basename(path)} の点検に失敗: {error}", Qgis.MessageLevel.Warning)
                return
            verdict, samples = result
            found = Found(verdict, samples)
            if state is not None:
                self._found[state] = found
            if verdict.ok and _key(path) in self._rebuilt:
                self._rebuilt.discard(_key(path))
                self.use_with(path, rebuilt=True)
                self._remove_stale(verdict)
                _log(f"{path} のピラミッドを作り直し済み（点検 {verdict.ms:.0f} ms で正常）")
                if self.message_bar is not None:
                    self.message_bar.pushMessage(TITLE, f"{os.path.basename(path)} のピラミッドを作り直し済み", Qgis.MessageLevel.Success, 5)
            elif verdict.ok:
                self._follow(path, found)
            else:
                _log(f"{path} のピラミッドが壊れている: {verdict.reason}（{self._where(verdict)}、点検 {verdict.ms:.0f} ms）",
                     Qgis.MessageLevel.Warning)
                self._broken(path, options, found)
            if self.finished is not None:
                self.finished(path, found)
        finally:
            self._next()

    @staticmethod
    def _where(verdict: Verdict) -> str:
        return {BESIDE: f"画像の隣の {verdict.ovr}", ELSEWHERE: f"キャッシュ・一時フォルダの {verdict.ovr}",
                INSIDE: "画像ファイルの中"}.get(verdict.where, verdict.where)

    def _follow(self, path: str, found: Found) -> None:
        """The image's layers read it as what was found says: without a broken pyramid, with a fine one."""
        if found.verdict.ok:
            self.use_with(path)
        elif found.local and os.path.isfile(found.local):
            self.use_local(path, found)
        else:
            self.use_without(path, found)

    def _broken(self, path: str, options: OverviewOptions, found: Found) -> None:
        """A broken pyramid: not used at once (one built on this PC before used instead), built again when it can be (module)."""
        from . import overviews_io

        if not found.local:
            found.local = find_local(path, options)
        if found.local:
            self.use_local(path, found)
        else:
            self.use_without(path, found)
        verdict = found.verdict
        name = os.path.basename(path)
        mode, why = self._plan(path, verdict, options)
        if _key(path) in self._rebuilt:
            # Built again, and broken again: not built a third time (said once).
            self._rebuilt.discard(_key(path))
            mode, why = "cannot", "作り直しても点検に不合格"
        elif mode != "cannot" and self._copying(path):
            _log(f"{name}: 手元にコピー中のため、コピーで点検・作り直し")
            return
        if mode == "cannot":
            found.cannot = why
            if found.local:
                _log(f"{name}: {why}。手元の作り直し済みのピラミッドで表示（{found.local}）")
            else:
                self._tell(found, errors.tagged(f"{name} のピラミッドが壊れている。{why}（ピラミッドなしで表示。縮小表示は低速）", "E512"),
                           Qgis.MessageLevel.Warning, 15)
            return
        if mode == "local" and found.local:
            _log(f"{name}: 手元の作り直し済みのピラミッドで表示（{LOCAL_WHY.get(why, why)}。{found.local}）")
            return
        ready = found.local + ".ovr" if found.local and mode == "replace" and verdict.where == BESIDE else ""
        found.rebuilding = True
        self._rebuilding[_key(path)] = (options, verdict)
        overviews_io.queue.rebuild(path, options, verdict, ovr_state(verdict.ovr) if verdict.ovr else (-1, 0),
                                   local=mode == "local", why=why, ready=ready)
        if ready:
            _log(f"{name}: 手元の作り直し済みのピラミッドで表示し、それで {verdict.ovr} の置き換えを再試行")
        else:
            where = "手元に" if mode == "local" else ""
            self._tell(found, f"{name} のピラミッドが壊れているため{where}作り直し中（完成までピラミッドなしで表示。縮小表示は低速）",
                       Qgis.MessageLevel.Warning, 10)

    @staticmethod
    def _plan(path: str, verdict: Verdict, options: OverviewOptions) -> tuple[str, str]:
        """
        How the pyramid is built again: ("replace", "") where it is, ("local",
        why) on this PC (it cannot be replaced there), ("cannot", why).
        """
        from . import overviews_io

        if not options.enabled:
            return "cannot", BUILDING_OFF
        if verdict.where == INSIDE:
            return "local", LOCAL_INSIDE
        if verdict.where == BESIDE and not overviews_io.writable_folder(os.path.dirname(os.path.abspath(verdict.ovr or path))):
            return "local", LOCAL_READ_ONLY
        return "replace", ""

    @staticmethod
    def _copying(path: str) -> bool:
        """Being copied to this PC (localCopy): its copy is checked and built again there, then put beside it on the share."""
        from . import local_copy_io

        return _key(path) in {_key(p) for p in local_copy_io.queue.pending()}

    def _tell(self, found: Found, text: str, level, seconds: int) -> None:
        if found.told:
            return
        found.told = True
        if self.message_bar is not None:
            self.message_bar.pushMessage(TITLE, text, level, seconds)

    # ---- the layers ------------------------------------------------------------------------------

    def use_without(self, path: str, found: Found) -> list[QgsRasterLayer]:
        """The image's layers read it without its pyramid, their stretch from its own values; those switched now."""
        layers = [layer for layer in layers_of(path) if not without_pyramid(layer) and not reads_local(layer)]
        if not layers:
            return []
        ids = [layer.id() for layer in layers]
        self.switching.emit(ids)
        done = []
        for layer in layers:
            if switch(layer, True):
                layer.setCustomProperty(PROPERTY, found.verdict.reason)
                stretch_from(layer, found.samples)
                done.append(layer)
        if done:
            _log(f"{os.path.basename(path)}: レイヤー {len(done)} 件をピラミッドなしで表示に切り替え")
            self.switched.emit([layer.id() for layer in done])
        return done

    def use_local(self, path: str, found: Found) -> list[QgsRasterLayer]:
        """
        The image's layers read it through the pyramid built on this PC
        (found.local, a VRT of it), known by the image (local_copy_io.ORIGINAL:
        a project saved names the image); those switched now.
        """
        from .local_copy_io import ORIGINAL

        vrt = found.local
        _remember(vrt, path)
        layers = [layer for layer in layers_of(path) if _key(reads_local(layer) or path) != _key(vrt)]
        if not layers:
            return []
        # A copy on this PC's pyramid (localCopy): the layer is still known by the image on the share.
        image = _image_of(path)
        # (An older one built here, read until now: removed once unused.)
        self._stale.update(v for v in (reads_local(layer) for layer in layers) if v)
        self.switching.emit([layer.id() for layer in layers])
        done = []
        source = QgsProviderRegistry.instance().encodeUri("gdal", {"path": vrt})
        for layer in layers:
            if _point(layer, source):
                layer.setCustomProperty(ORIGINAL, image)
                layer.setCustomProperty(PROPERTY, found.verdict.reason)
                # Its statistics are read from the new pyramid now: QGIS's own stretch.
                if not stretch_again(layer):
                    stretch_from(layer, found.samples)
                done.append(layer)
        if done:
            _log(f"{os.path.basename(path)}: レイヤー {len(done)} 件を手元に作り直したピラミッドで表示に切り替え（{vrt}）")
            self.switched.emit([layer.id() for layer in done])
        return done

    def use_with(self, path: str, rebuilt: bool = False) -> list[QgsRasterLayer]:
        """
        The image's layers read it with its pyramid again (fine now), those
        reading one built on this PC too (which is then removed); after it was
        built again, GDAL's statistics from the broken one are cleared first
        and the stretch computed again. Those switched now.
        """
        from .local_copy_io import ORIGINAL

        layers = [layer for layer in layers_of(path) if without_pyramid(layer) or reads_local(layer)]
        if not layers and not rebuilt:
            return []
        ids = [layer.id() for layer in layers]
        if ids:
            self.switching.emit(ids)
        built_here = set()
        for layer in layers:
            vrt = reads_local(layer)
            if vrt:
                built_here.add(vrt)
                if _point(layer, QgsProviderRegistry.instance().encodeUri("gdal", {"path": path})):
                    # Back on the image itself; a copy on this PC's layer stays known by the image on the share.
                    if _image_of(path) != path:
                        layer.setCustomProperty(ORIGINAL, _image_of(path))
                    else:
                        layer.removeCustomProperty(ORIGINAL)
            else:
                switch(layer, False)
            layer.removeCustomProperty(PROPERTY)
        if rebuilt or built_here:
            # Statistics GDAL computed from the broken pyramid (kept in the .aux.xml: everyone's QGIS would draw with them).
            clear_statistics(path)
            for layer in layers_of(path):
                layer.dataProvider().reloadData()
                stretch_again(layer)
        for vrt in built_here:
            if not drop_local(vrt):
                self._stale.add(vrt)
        if layers:
            _log(f"{os.path.basename(path)}: レイヤー {len(layers)} 件をピラミッドありの表示に戻した")
            self.switched.emit(ids)
        return layers

    # ---- built again -----------------------------------------------------------------------------

    def _remove_stale(self, now: Verdict) -> None:
        """
        The broken .ovr left in the cache or temporary folder removed, and the
        pyramids built on this PC no longer read (one still open stays: the
        cache's clearing takes it).
        """
        for ovr in list(self._stale):
            if now.ovr and _key(ovr) == _key(now.ovr):
                self._stale.discard(ovr)
                continue
            if local_original(ovr) or os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(ovr)))) == LOCAL_FOLDER:
                if drop_local(ovr):
                    self._stale.discard(ovr)
                continue
            try:
                # (Its name, an image's in the cache folder, may be long: long_path.)
                os.remove(long_path(ovr))
                self._stale.discard(ovr)
                _log(f"破損した {ovr} を削除")
            except FileNotFoundError:
                self._stale.discard(ovr)
            except OSError:
                pass

    def rebuilding(self, path: str) -> bool:
        """Whether the image's pyramid is being built again."""
        return _key(path) in self._rebuilding

    def rebuilt(self, path: str, kind: str, error: Optional[str] = None, outcome=None) -> None:
        """
        A rebuild ended (overviews_io's queue): built, the image is checked
        again, and its layers then read the new pyramid (use_with); built on
        this PC, its layers read that (use_local); failed, they go on as they
        were (said once).
        """
        from . import overviews_io

        options, old = self._rebuilding.pop(_key(path), None) or (overviews_io.current, None)
        name = os.path.basename(path)
        found = self.found(path)
        if found is not None:
            found.rebuilding = False
        if kind == overviews_io.GONE:
            # A copy on this PC deleted meanwhile (no layer read it any more): nothing to build again, nothing to say.
            self._rebuilt.discard(_key(path))
            return
        if kind == overviews_io.LOCAL and outcome is not None and outcome.ovr:
            _remember(outcome.ovr, path)
            if found is None:
                # The image or its .ovr changed meanwhile: checked again (the pyramid built here is found then).
                self.request(layers_of(path), options, force=True)
                return
            again = bool(found.local) and _key(found.local) == _key(outcome.ovr)
            found.local = outcome.ovr
            self.use_local(path, found)
            why = LOCAL_WHY.get(outcome.why, outcome.why)
            if again:
                _log(f"{name}: {why}（手元に作り直したピラミッドで表示を継続）")
            else:
                _log(f"{name}: ピラミッドを手元で作り直し済み（{why}。{outcome.ovr}）")
                if self.message_bar is not None:
                    self.message_bar.pushMessage(TITLE, f"{name} のピラミッドを手元で作り直し済み（{why}）", Qgis.MessageLevel.Success, 8)
            return
        if kind in (overviews_io.BUILT, overviews_io.CACHED, overviews_io.TEMPORARY, overviews_io.OTHERS):
            self._rebuilt.add(_key(path))
            if old is not None and old.where == ELSEWHERE and old.ovr:
                self._stale.add(old.ovr)
            layers = layers_of(path)
            if layers:
                self.request(layers, options, force=True)
            else:
                # No layer reads it now: only GDAL's statistics from the broken pyramid go.
                self._rebuilt.discard(_key(path))
                clear_statistics(path)
            return
        why = {overviews_io.IN_USE: IN_USE, overviews_io.NO_CACHE: "キャッシュフォルダなし",
               overviews_io.UNSUPPORTED: "この GDAL ではキャッシュに配置不可",
               overviews_io.READ_ONLY: "フォルダは書き込み不可、キャッシュフォルダもなし"}.get(kind) or error or kind or "理由不明"
        if found is not None and found.local:
            _log(f"{name}: ピラミッドを作り直し不可（{why}）。手元の作り直し済みのピラミッドで表示を継続", Qgis.MessageLevel.Warning)
            return
        if self.message_bar is not None and error != "取消":
            self.message_bar.pushMessage(TITLE, errors.tagged(f"{name} のピラミッドは作り直し不可: {why}（ピラミッドなしで表示を継続）", "E512"),
                                         Qgis.MessageLevel.Warning, 15)
        _log(f"{name}: ピラミッドを作り直し不可（{why}）。ピラミッドなしで表示を継続", Qgis.MessageLevel.Warning)


#: The plugin's checks (one for all the docks).
repair = PyramidRepair()


@contextmanager
def read_another_way(layer: QgsRasterLayer) -> Iterator[None]:
    """
    A layer being pointed at another file of its image (手元のコピー, COG):
    what holds the file it reads lets go of it before, and 観測記録 reads its
    gaps on the new one after, as when its pyramid changes.
    """
    ids = [layer.id()]
    repair.switching.emit(ids)
    try:
        yield
    finally:
        repair.switched.emit(ids)
