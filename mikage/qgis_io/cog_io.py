"""
裏で COG に変換して描画を速くする (`localCopy.cog`, core/cog.py; tsudo
2026-12-16: 「最初は生画像を表示しつつオーバービューでやりながら、裏でCOGに変換
してて、作り終わったらそっちに切り替え…ただ、生画像の描画に影響を及ぼさない程度
に裏で」).

- Which: an image slow to draw (in strips, one huge block, JPEG 2000, NITF
  in JPEG) of at least `cogMinMB` of pixels, however it was added, wherever
  it is (a share or this PC). Not a VRT (位置ずらし, complex SAR, a pyramid
  built on this PC read through one), a file of several images, complex
  pixels, a tiled image (its pyramid is enough).
- When: after the image is shown, its copy made (localCopy) and its pyramids
  built (overviews): the COG is made from what the layer reads then (the
  copy, or the image), its pyramid taken as it is (no broken one: overview_repair).
  One at a time, in order; an image closed meanwhile is dropped (stopped).
- Without slowing the drawing: gdal_translate in a process of its own (not
  GDAL's cache in QGIS), one core, a cache of 256 MB, the lowest priority
  (Windows IDLE and I/O very low; nice 19 and I/O idle), and stopped
  (suspended) while a map is drawn and half a second after, and while a
  pyramid is built or an image copied (Throttle, DrawWatch).
- Where: beside the copies (`cog-<copy_name>`: the same folder, `maxGB`,
  temp or cache, 「未使用のコピーを消去」), named as the image (`.tif`), with
  the files GDAL reads with it (.IMD, .RPB…), `mikage-copy.json` (kind cog)
  written last. An image replaced (another size or time) is made again.
- Then its layers read the COG (local_copy_io.switch_layer: style, correction
  and CRS kept, ORIGINAL the image), and its plain copy, no longer read, goes.
  An image opened again (this QGIS, or kept: cache) reads its COG at once.
- An image not made into a COG (an error, no room, changed meanwhile) is read
  as before and not tried again in this QGIS until it changes.
"""
from __future__ import annotations

import ctypes
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from osgeo import gdal
from qgis.core import Qgis, QgsMapLayer, QgsMessageLog, QgsProject, QgsRasterLayer
from qgis.PyQt.QtCore import QObject, QTimer

from ..core import errors
from ..core.cog import Raster, compression, file_name, room_needed, translate_args, why_not as raster_why_not
from ..core.local_copy import (
    COG, COG_PREFIX, COPY, GB, MB, REPLACE_WAITS, CopyInfo, LocalCopyOptions, copy_name, place_key, relative_name,
    reserve_for, same_folder_files, still_same, to_evict,
)
from . import local_copy_io, overviews_io, placement_io
from .tasks import LOG_TAG, Cancelled, FunctionTask, abandon, run_task

TITLE = "COG"
#: Outcomes of a COG made.
MADE, NO_ROOM, CHANGED = "made", "no-room", "changed"
#: The map drawn: the COG goes on this long after the last drawing ended (a person moving the map draws again soon).
QUIET_MS = 500
#: A drawing never said to have ended: the COG goes on after this long all the same.
LONGEST_HOLD_MS = 120_000
#: How often the images waiting are looked at (their copy and pyramids done, the map quiet).
TICK_MS = 1000
#: gdal_translate's cache (MB): small, the memory is QGIS's.
CACHE_MB = 256
#: Why the COG waits (Throttle): a map drawn, a pyramid built or an image copied.
DRAWING, BUSY = "drawing", "busy"
#: The files of an image not taken beside its COG: its pyramid and GDAL's notes are inside the COG.
NOT_SIDECARS = (".ovr", ".aux.xml", ".msk", ".part", ".vrt")


def _log(text: str, level=Qgis.MessageLevel.Info) -> None:
    """A step in the log (ログメッセージの「MIKAGE」タブ, 「COG: …」; any thread)."""
    QgsMessageLog.logMessage(f"{TITLE}: {text}", LOG_TAG, level, notifyUser=False)


def _mb(n: int) -> str:
    return f"{n / MB:,.0f} MB" if n < GB else f"{n / GB:.2f} GB"


class CogError(errors.Coded, RuntimeError):
    """An image could not be made into a COG; why in `detail`."""

    code = "E513"


# ---- which images ---------------------------------------------------------------------------------

#: Images looked at in a thread just before they are asked about (`look_at`), and how long that holds (s).
_looked: dict[str, tuple[float, Raster]] = {}
LOOKED_FOR = 60.0


def look_at(path: str) -> None:
    """An image about to be added, read here (in a thread: open_ahead.py) for the main thread to ask about."""
    now = time.monotonic()
    for old in [p for p, (at, _r) in list(_looked.items()) if now - at > LOOKED_FOR]:
        _looked.pop(old, None)
    raster = raster_of(path) if local_copy_io.current.enabled and local_copy_io.current.cog else None
    if raster is not None:
        _looked[path] = (now, raster)


def raster_of(path: str) -> Optional[Raster]:
    """The image as GDAL opens it (what tells whether it is slow to draw); None when GDAL cannot open it."""
    at, known = _looked.get(path, (0.0, None))
    if known is not None and time.monotonic() - at < LOOKED_FOR:
        return known
    try:
        ds = gdal.OpenEx(path, gdal.OF_RASTER | gdal.OF_READONLY)
    except RuntimeError:
        ds = None
    if ds is None or ds.RasterCount == 0:
        return None
    band = ds.GetRasterBand(1)
    dtype = band.DataType
    driver = ds.GetDriver().ShortName
    packed = (ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE") or "") if driver != "NITF" else (ds.GetMetadataItem("NITF_IC") or "")
    out = Raster(driver, ds.RasterXSize, ds.RasterYSize, ds.RasterCount, tuple(band.GetBlockSize()),
                 max(1, gdal.GetDataTypeSize(dtype) // 8), bool(gdal.DataTypeIsComplex(dtype)), packed,
                 bool(ds.GetSubDatasets()))
    ds = None
    return out


def why_not(path: str, options: Optional[LocalCopyOptions] = None) -> str:
    """Why an image is not made into a COG ('' when it is): the reason for the log."""
    options = options or local_copy_io.current
    if not options.enabled:
        return "localCopy が false"
    if not options.cog:
        return "localCopy.cog が false"
    if not path or "://" in path or path.startswith("/vsi"):
        return "URL の画像"
    if is_cog(path):
        return "COG そのもの"
    raster = raster_of(path)
    if raster is None:
        return f"画像として読み込み不可（{gdal.GetLastErrorMsg() or path}）"
    return raster_why_not(raster, options.cog_min_mb)


def image_of(path: str) -> str:
    """The image a file read is: the one on the share for a copy (localCopy), a COG or a pyramid built on this PC, else itself."""
    from .overview_repair import local_original

    built_for = local_original(path)
    return (local_copy_io.original_of(path) or (local_copy_io.original_of(built_for) if built_for else None)
            or built_for or path)


def layers_of(original: str, project: Optional[QgsProject] = None) -> list[QgsRasterLayer]:
    """The project's layers reading an image: itself, its copy, its COG or a pyramid built on this PC for one."""
    project = project or QgsProject.instance()
    key = place_key(original)
    out = []
    for layer in project.mapLayers().values():
        path = overviews_io.local_path(layer)
        if path and place_key(image_of(path)) == key:
            out.append(layer)
    return out


# ---- the COGs -------------------------------------------------------------------------------------

def folder_name(original: str) -> str:
    """The folder of an image's COG: `cog-` and the 16 letters of its copy's (core/local_copy.copy_name)."""
    return COG_PREFIX + copy_name(original)


def is_cog(path: str) -> bool:
    """Whether a file is a COG made on this PC (its folder's META says so)."""
    if not path or not os.path.basename(os.path.dirname(os.path.abspath(path))).startswith(COG_PREFIX):
        return False
    if not local_copy_io.original_of(path):
        return False
    info = local_copy_io._read_meta(os.path.dirname(path))
    return info is not None and info.kind == COG


def cog_of(original: str, options: Optional[LocalCopyOptions] = None) -> Optional[str]:
    """
    The COG of an image made before (this QGIS, or kept: "cache") when the
    image is still as it was then and the COG is there; None otherwise.
    """
    options = options or local_copy_io.current
    if not (options.enabled and options.cog) or not original or "://" in original or original.startswith("/vsi"):
        return None
    try:
        base = local_copy_io.base_folder(options)
    except OSError:
        return None
    found = []
    for folder in local_copy_io._folders_of(original, base, folder_name(original)):
        info = local_copy_io._read_meta(folder)
        if info is not None and info.kind == COG and place_key(info.source) == place_key(original):
            found.append(info)
    if not found:
        return None
    try:
        st = os.stat(original)
    except OSError:
        return None
    for info in sorted(found, key=lambda i: i.used, reverse=True):
        if not still_same(info, st.st_size, st.st_mtime):
            _log(f"{info.folder} は不使用: 元の画像が変更済み（大きさ {info.size:,} → {st.st_size:,}）")
            continue
        if not os.path.isfile(info.image):
            _log(f"{info.folder} は不使用: COG なし")
            continue
        try:
            local_copy_io._write_meta(CopyInfo(info.folder, info.source, info.size, info.mtime, info.files, info.bytes,
                                               time.time(), COG))
        except OSError:
            pass
        local_copy_io._remember(info.image, info.source)
        return info.image
    return None


@dataclass(frozen=True)
class Outcome:
    kind: str
    #: The image (on the share, or on this PC).
    original: str
    #: Its COG (MADE).
    cog: str = ""
    #: The COG's bytes (MADE), or the room needed (NO_ROOM).
    bytes: int = 0
    #: Seconds it took, and of them stopped for the drawing (MADE).
    took: float = 0.0
    paused: float = 0.0


def _sidecars(source: str, folder: str, cog_name: str) -> list[str]:
    """
    The files GDAL reads with the image in its folder (.IMD, .RPB, .tfw…)
    copied beside its COG (a pyramid's VRT: those of the image it reads).
    Their names, as kept in META.
    """
    from .overview_repair import local_original

    image = local_original(source) or source
    try:
        ds = gdal.OpenEx(image, gdal.OF_RASTER | gdal.OF_READONLY)
        listed = (ds.GetFileList() or []) if ds is not None else []
    except RuntimeError:
        listed = []
    ds = None
    out = []
    for f in same_folder_files(image, listed)[1:]:
        name = relative_name(image, f)
        if name.lower().endswith(NOT_SIDECARS) or name == cog_name:
            continue
        target = os.path.join(folder, *name.split("/"))
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(f, target)
            out.append(name)
        except OSError as error:
            _log(f"{os.path.basename(f)} は COG の隣にコピー不可（{error}）", Qgis.MessageLevel.Warning)
    return out


def _compressions() -> list[str]:
    """The compressions GDAL's COG driver has (ZSTD where it was built with it)."""
    driver = gdal.GetDriverByName("COG")
    listed = (driver.GetMetadataItem("DMD_CREATIONOPTIONLIST") or "") if driver is not None else ""
    return [c for c in ("ZSTD", "DEFLATE", "LZW") if f"<Value>{c}</Value>" in listed]


def make_cog(original: str, source: str, options: LocalCopyOptions, resampling: str = "AVERAGE", busy: set = frozenset(),
             fresh: bool = False, progress: Callable[[float], None] = lambda p: None,
             cancelled: Callable[[], bool] = lambda: False, started: Callable[[str], None] = lambda folder: None) -> Outcome:
    """
    A COG of an image (`original`) made from what its layers read (`source`:
    the image, its copy), beside the copies, making room under `maxGB` from
    those not in `busy` (in_use). `fresh`: its pyramid is broken (not taken:
    the COG builds its own). Raises Cancelled when `cancelled()` turns true
    (nothing is left), CogError when it cannot be made.
    """
    begun = time.perf_counter()
    try:
        before = os.stat(original)
    except OSError as error:
        raise CogError(detail=str(error)) from None
    raster = raster_of(source)
    if raster is None:
        raise CogError(detail=gdal.GetLastErrorMsg() or source)
    exe = overviews_io.gdal_program("gdal_translate")
    if exe is None:
        raise CogError("gdal_translate なし", detail="QGIS の GDAL のプログラム（gdal_translate）が見つからない")
    need = room_needed(raster)
    try:
        base = local_copy_io.base_folder(options, make=True)
        usage = shutil.disk_usage(base)
    except OSError as error:
        raise CogError("手元のフォルダは作成不可", detail=str(error)) from None
    have = local_copy_io.copies(base)
    busy = set(busy) | local_copy_io.working()
    evict = to_evict(have, need, int(options.max_gb * GB), busy)
    freed = sum(c.bytes for c in evict or [])
    if evict is None or usage.free + freed - need < reserve_for(usage.total):
        _log(f"{os.path.basename(original)} は容量不足のため COG に変換しない（最大 {_mb(need)}、上限 {options.max_gb:g} GB、"
             f"ディスクの空き {_mb(usage.free)}）", Qgis.MessageLevel.Warning)
        return Outcome(NO_ROOM, original, bytes=need)
    if evict:
        gone = [old for old in evict if local_copy_io.drop(old.folder)]
        _log(f"空き容量を確保するため未使用のコピー・COG を {len(gone)} / {len(evict)} 件消去（{_mb(sum(c.bytes for c in gone))}）")
    folder = local_copy_io._fresh_folder(original, base, busy, folder_name(original))
    started(folder)
    name = file_name(original)
    compress = compression(_compressions())
    _log(f"変換開始: {source} → {folder}（{raster.width:,} × {raster.height:,} × {raster.bands} バンド、画素 {_mb(raster.pixel_bytes)}、"
         f"{compress}{'、ピラミッドは作り直し' if fresh else ''}）")
    try:
        os.makedirs(folder, exist_ok=True)
        # What gdal_translate reads: a VRT of the image (named in it in UTF-8: no path with Japanese letters goes on
        # its command line), with what the image's .aux.xml said (no-data, georeferencing) and its pyramid.
        from .overview_repair import NO_PYRAMID

        ds = gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY, open_options=[NO_PYRAMID] if fresh else [])
        if ds is None:
            raise CogError(detail=gdal.GetLastErrorMsg() or source)
        made = gdal.Translate(os.path.join(folder, "source.vrt"), ds, format="VRT")
        ok = made is not None
        made = ds = None
        if not ok:
            raise CogError("VRT は作成不可", detail=gdal.GetLastErrorMsg())
        part = "image.part.tif"
        paused = run_translate(translate_args(exe, "source.vrt", part, compress, resampling, CACHE_MB), folder, progress,
                               cancelled)
        target = os.path.join(folder, part)
        check = gdal.OpenEx(target, gdal.OF_RASTER | gdal.OF_READONLY)
        good = check is not None and (check.RasterXSize, check.RasterYSize, check.RasterCount) == \
            (raster.width, raster.height, raster.bands)
        check = None
        if not good:
            raise CogError("COG は画像として読み込み不可", detail=f"{target}（{gdal.GetLastErrorMsg() or '大きさかバンド数が異なる'}）")
        final = os.path.join(folder, name)
        local_copy_io.replace(target, final, REPLACE_WAITS, cancelled)
        for leftover in ("source.vrt", "gdal_translate.log"):
            try:
                os.remove(os.path.join(folder, leftover))
            except OSError:
                pass
        sidecars = _sidecars(source, folder, name)
        after = os.stat(original)
        if not still_same(CopyInfo(folder, original, before.st_size, before.st_mtime, (), 0, 0), after.st_size, after.st_mtime):
            _log(f"{os.path.basename(original)} は変換中に変更された。COG を消去し、元の画像を表示", Qgis.MessageLevel.Warning)
            local_copy_io.drop(folder)
            return Outcome(CHANGED, original)
        files = (name, *sidecars)
        total = sum(os.path.getsize(os.path.join(folder, *f.split("/"))) for f in files)
        local_copy_io._write_meta(CopyInfo(folder, original, before.st_size, before.st_mtime, files, total, time.time(), COG),
                                  REPLACE_WAITS)
    except OSError as error:
        _log(f"{os.path.basename(original)} の COG への変換に失敗: {error!r}", Qgis.MessageLevel.Warning)
        local_copy_io.drop(folder)
        raise CogError(detail=str(error)) from None
    except CogError as error:
        _log(f"{os.path.basename(original)} の COG への変換に失敗: {error}（{error.detail}）", Qgis.MessageLevel.Warning)
        local_copy_io.drop(folder)
        raise
    except BaseException as error:
        _log(f"{os.path.basename(original)} の COG への変換を中止: " +
             ("取り消し" if isinstance(error, Cancelled) else repr(error)), Qgis.MessageLevel.Info)
        local_copy_io.drop(folder)
        raise
    local_copy_io._remember(final, original)
    took = time.perf_counter() - begun
    _log(f"変換完了: {final}（{_mb(total)}、{took:.1f} 秒。うち地図の描画などで一時停止 {paused:.1f} 秒）")
    progress(100.0)
    return Outcome(MADE, original, final, total, took, paused)


# ---- gdal_translate, slowed down ------------------------------------------------------------------

def _flags() -> int:
    """The process flags: no console window, the lowest priority (Windows)."""
    if sys.platform != "win32":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0x00000040)


#: Linux's ioprio_set by machine (x86-64, ARM64), its class "idle" (3) and "a process" (1).
_IOPRIO_SET = {"x86_64": 251, "amd64": 251, "aarch64": 30, "arm64": 30}
_IOPRIO_IDLE = 3 << 13


def _lower(process: subprocess.Popen) -> None:
    """The process's I/O (and on Linux, macOS its CPU) priority lowered as far as it goes; nothing when it cannot be."""
    if sys.platform == "win32":
        try:
            # (ProcessIoPriority = 33; 0 = very low: what Windows gives a process in "background mode".)
            from ctypes import wintypes

            very_low = ctypes.c_ulong(0)
            ctypes.windll.ntdll.NtSetInformationProcess(wintypes.HANDLE(int(process._handle)), 33, ctypes.byref(very_low),
                                                        ctypes.sizeof(very_low))
        except (AttributeError, OSError, ValueError):
            pass
        return
    try:
        os.setpriority(os.PRIO_PROCESS, process.pid, 19)
    except (OSError, AttributeError):
        pass
    number = _IOPRIO_SET.get(platform.machine().lower()) if sys.platform.startswith("linux") else None
    if number is not None:
        try:
            ctypes.CDLL(None, use_errno=True).syscall(number, 1, process.pid, _IOPRIO_IDLE)
        except (AttributeError, OSError):
            pass


def suspend(process: subprocess.Popen, stop: bool) -> bool:
    """The process stopped (`stop`) or let go on: Windows NtSuspendProcess / NtResumeProcess, else SIGSTOP / SIGCONT."""
    try:
        if sys.platform == "win32":
            from ctypes import wintypes

            ntdll = ctypes.windll.ntdll
            call = ntdll.NtSuspendProcess if stop else ntdll.NtResumeProcess
            return call(wintypes.HANDLE(int(process._handle))) == 0
        os.kill(process.pid, signal.SIGSTOP if stop else signal.SIGCONT)
        return True
    except (AttributeError, OSError, ValueError):
        return False


class Throttle:
    """
    The gdal_translate running now, stopped while anything holds it (a map
    drawn: DRAWING, a pyramid or a copy: BUSY) and let go on once nothing
    does. Any thread.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._holds: set = set()
        self._stopped = False
        self._since = 0.0
        #: Of the process now: seconds stopped, and how many times.
        self.paused = 0.0
        self.pauses = 0

    def attach(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._process, self._stopped, self.paused, self.pauses = process, False, 0.0, 0
            self._apply()

    def detach(self) -> float:
        """The process ended (or about to be stopped for good): let go on if stopped. Seconds it was stopped."""
        with self._lock:
            if self._process is not None and self._stopped:
                suspend(self._process, False)
                self.paused += time.monotonic() - self._since
            self._process, self._stopped = None, False
            return self.paused

    def hold(self, why: str) -> None:
        with self._lock:
            self._holds.add(why)
            self._apply()

    def release(self, why: str) -> None:
        with self._lock:
            self._holds.discard(why)
            self._apply()

    def holding(self) -> set:
        with self._lock:
            return set(self._holds)

    def stopped(self) -> bool:
        with self._lock:
            return self._stopped

    def _apply(self) -> None:
        process = self._process
        want = bool(self._holds)
        if process is None or process.poll() is not None or want == self._stopped:
            return
        if suspend(process, want):
            self._stopped = want
            if want:
                self._since = time.monotonic()
                self.pauses += 1
            else:
                self.paused += time.monotonic() - self._since


#: The plugin's throttle (one COG is made at a time).
throttle = Throttle()


def _others_busy() -> bool:
    """Whether a pyramid is being built or an image copied now: the image shown needs them first."""
    return bool(overviews_io.queue.building() or local_copy_io.queue.copying())


def _read_progress(stream, state: dict) -> None:
    """gdal_translate's progress: its first line ("Input file size is …") passed, then as gdaladdo's ("0...10...")."""
    stream.readline()
    overviews_io._read_progress(stream, state)


def run_translate(args: Sequence[str], folder: str, progress: Callable[[float], None] = lambda p: None,
                  cancelled: Callable[[], bool] = lambda: False) -> float:
    """
    gdal_translate run in `folder` (its names without a folder), slowed down
    (_flags, _lower, the throttle). Raises Cancelled when `cancelled()` turns
    true (the process is stopped), CogError when it fails. Seconds it was stopped.
    """
    # GDAL's own cache folder is not given: gdal_translate writes only in its folder, and GDAL's index stays QGIS's.
    env = {k: v for k, v in os.environ.items() if k != overviews_io.PROXY_DIR}
    errors_path = os.path.join(folder, "gdal_translate.log")
    state: dict = {"percent": 0.0}
    paused = 0.0
    with open(errors_path, "wb") as errors_file:
        try:
            process = subprocess.Popen(list(args), cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=errors_file, creationflags=_flags())
        except OSError as error:
            raise CogError("gdal_translate の起動に失敗", detail=str(error)) from None
        _lower(process)
        reader = threading.Thread(target=_read_progress, args=(process.stdout, state), name="mikage-cog", daemon=True)
        reader.start()
        throttle.attach(process)
        shown = -1.0
        try:
            while True:
                try:
                    process.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if cancelled():
                    raise Cancelled()
                if _others_busy():
                    throttle.hold(BUSY)
                else:
                    throttle.release(BUSY)
                if state["percent"] != shown:
                    shown = state["percent"]
                    progress(shown * 0.98)
        finally:
            throttle.release(BUSY)
            paused = throttle.detach()
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(2)
            process.stdout.close()
    if cancelled():
        raise Cancelled()
    if process.returncode != 0:
        try:
            with open(errors_path, "rb") as f:
                lines = [ln.strip() for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
        except OSError:
            lines = []
        raise CogError("gdal_translate が失敗", detail=lines[-1] if lines else f"終了コード {process.returncode}")
    return paused


# ---- the map drawn --------------------------------------------------------------------------------

class DrawWatch(QObject):
    """
    The map canvases watched: while one draws, and QUIET_MS after the last
    drawing ended, the COG being made is stopped (the image shown is drawn
    as if nothing ran behind it).
    """

    def __init__(self, throttle_: Throttle = throttle, parent=None):
        super().__init__(parent)
        self.throttle = throttle_
        self._canvases: list = []
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.setInterval(QUIET_MS)
        self._quiet.timeout.connect(self._quiet_over)
        self._guard = QTimer(self)
        self._guard.setSingleShot(True)
        self._guard.setInterval(LONGEST_HOLD_MS)
        self._guard.timeout.connect(self._give_back)

    def watch(self, canvases) -> None:
        for canvas in canvases:
            if canvas is None or any(canvas is c for c in self._canvases):
                continue
            try:
                canvas.renderStarting.connect(self._drawing)
                canvas.mapCanvasRefreshed.connect(self._drawn)
            except (AttributeError, RuntimeError):
                continue
            self._canvases.append(canvas)

    def _drawing(self) -> None:
        self._quiet.stop()
        if DRAWING not in self.throttle.holding():
            self._guard.start()
        self.throttle.hold(DRAWING)

    def _drawn(self) -> None:
        self._quiet.start()

    def _quiet_over(self) -> None:
        drawing = False
        for canvas in list(self._canvases):
            try:
                drawing = drawing or canvas.isDrawing()
            except RuntimeError:
                self._canvases = [c for c in self._canvases if c is not canvas]
        if drawing:
            self._quiet.start()
            return
        self._guard.stop()
        self.throttle.release(DRAWING)

    def _give_back(self) -> None:
        _log(f"地図の描画が {LONGEST_HOLD_MS // 1000} 秒終わらないため、COG への変換を続行")
        self.throttle.release(DRAWING)

    def stop(self) -> None:
        for canvas in self._canvases:
            for signal_, slot in ((getattr(canvas, "renderStarting", None), self._drawing),
                                  (getattr(canvas, "mapCanvasRefreshed", None), self._drawn)):
                try:
                    signal_.disconnect(slot)
                except (AttributeError, RuntimeError, TypeError):
                    pass
        self._canvases = []
        self._quiet.stop()
        self._guard.stop()
        self.throttle.release(DRAWING)


# ---- the layers -----------------------------------------------------------------------------------

def switch_layers(original: str, cog: str, project: Optional[QgsProject] = None) -> list[QgsRasterLayer]:
    """
    The project's layers of an image (reading it, its copy, or a pyramid built
    on this PC for one) switched to its COG; those read through another VRT
    (位置ずらし) stay. The plain copy no longer read goes.
    """
    project = project or QgsProject.instance()
    out = []
    for layer in layers_of(original, project):
        path = overviews_io.local_path(layer)
        if not path or place_key(path) == place_key(cog):
            continue
        if local_copy_io.switch_layer(layer, cog, original, back=path):
            out.append(layer)
    if out:
        _drop_copies(original, project)
    return out


def _drop_copies(original: str, project: Optional[QgsProject] = None) -> int:
    """The plain copies of an image no layer reads any more (its COG is read): deleted. How many."""
    try:
        base = local_copy_io.base_folder()
    except OSError:
        return 0
    busy = local_copy_io.in_use(project)
    n = 0
    for folder in local_copy_io._folders_of(original, base):
        info = local_copy_io._read_meta(folder)
        if info is None or info.kind != COPY or place_key(folder) in busy:
            continue
        if local_copy_io.drop(folder):
            n += 1
            _log(f"{os.path.basename(original)} の手元のコピーは COG に置き換えたため消去（{_mb(info.bytes)}）")
    return n


# ---- the queue ------------------------------------------------------------------------------------

class CogQueue:
    """The images waiting to be made into COGs, one at a time, each once shown, copied and with its pyramids."""

    def __init__(self):
        #: The images (as their layers know them: ORIGINAL), in order.
        self._waiting: list[str] = []
        self._task: Optional[FunctionTask] = None
        self._current: Optional[str] = None
        #: What the COG is made from, and its folder (not deleted to make room meanwhile: local_copy_io.working).
        self._source: Optional[str] = None
        self._folder: Optional[str] = None
        self._timer: Optional[QTimer] = None
        self.message_bar = None
        self._switched = 0
        self._reused = 0
        #: Images not made into a COG in this QGIS (place_key → (why, size, time)): not tried again until they change.
        self._given_up: dict = {}
        #: The image being made was closed (its task stopped for that, not by the person): made when it is opened again.
        self._closed = False
        #: `overviews.resampling` (the COG's own pyramid, when the image's is not taken).
        self.resampling = "AVERAGE"
        #: Called with each Outcome, or the error (tests).
        self.finished: Optional[Callable[[Optional[Outcome], Optional[str]], None]] = None

    def pending(self) -> list[str]:
        return ([self._current] if self._current else []) + list(self._waiting)

    def working(self) -> list[str]:
        """What is read and written for the COG being made now (any thread)."""
        return [p for p in (self._source, self._folder) if p]

    def request(self, layers: Sequence[QgsMapLayer], message_bar=None) -> list[str]:
        """
        The layers' images to make into COGs queued (made once each is shown,
        copied and with its pyramids); those made before read at once. The
        images queued.
        """
        options = local_copy_io.current
        if not (options.enabled and options.cog):
            return []
        if message_bar is not None:
            self.message_bar = message_bar
        known = {place_key(p) for p in self.pending()}
        queued = []
        for layer in layers:
            path = overviews_io.local_path(layer)
            if not path or is_cog(path):
                continue
            if placement_io.read_by(path):
                # Placed as its file says (placement_io): read through its VRT, as it is.
                _log(f"{os.path.basename(path)}（レイヤー「{layer.name()}」）は COG に変換しない: ファイルの位置情報に合わせて再配置して表示中")
                continue
            original = image_of(path)
            key = place_key(original)
            if key in known:
                continue
            name = os.path.basename(original)
            made = cog_of(original, options)
            if made:
                _log(f"{name}（レイヤー「{layer.name()}」）は作成済みの COG を使用: {made}")
                if switch_layers(original, made):
                    self._reused += 1
                    self._tell()
                continue
            given = self.given_up(original)
            if given:
                continue
            why = why_not(path, options)
            if why:
                if not why.startswith("小さい"):
                    _log(f"{name}（レイヤー「{layer.name()}」）は COG にしない: {why}")
                continue
            raster = raster_of(path)
            from ..core.cog import why_slow

            _log(f"{name}（レイヤー「{layer.name()}」）を COG への変換待ちに追加（{why_slow(raster) if raster else ''}。"
                 "表示・コピー・ピラミッドの後、地図の描画中以外に変換）")
            self._waiting.append(original)
            known.add(key)
            queued.append(original)
        if queued:
            self._start_timer()
        return queued

    def given_up(self, original: str) -> Optional[str]:
        """Why an image was not made into a COG in this QGIS, while it is as it was then; else None."""
        known = self._given_up.get(place_key(original))
        if known is None:
            return None
        why, size, mtime = known
        try:
            st = os.stat(original)
        except OSError:
            return why
        if st.st_size == size and abs(st.st_mtime - mtime) < 2.0:
            return why
        self._given_up.pop(place_key(original), None)
        return None

    def forget(self) -> None:
        """The images not made into COGs may be tried again (room made)."""
        self._given_up.clear()

    def _give_up(self, original: str, why: str) -> None:
        try:
            st = os.stat(original)
            self._given_up[place_key(original)] = (why, st.st_size, st.st_mtime)
        except OSError:
            self._given_up[place_key(original)] = (why, -1, 0.0)

    def _start_timer(self) -> None:
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setInterval(TICK_MS)
            self._timer.timeout.connect(self.tick)
        if not self._timer.isActive():
            self._timer.start()
        QTimer.singleShot(0, self.tick)

    def tick(self) -> None:
        """The next image started when its copy and pyramids are done; one closed meanwhile dropped (stopped)."""
        if self._task is not None:
            if self._current and not layers_of(self._current):
                _log(f"{os.path.basename(self._current)} は閉じられたため COG への変換を取消")
                self._closed = True
                self._task.cancel()
            return
        for original in list(self._waiting):
            layers = layers_of(original)
            if not layers:
                self._waiting.remove(original)
                _log(f"{os.path.basename(original)} は閉じられたため COG に変換しない")
                continue
            ready = self._ready(original, layers)
            if ready is None:
                continue
            self._waiting.remove(original)
            self._start(original, *ready)
            return
        if not self._waiting and self._timer is not None:
            self._timer.stop()

    def _ready(self, original: str, layers: Sequence[QgsRasterLayer]) -> Optional[tuple[str, bool]]:
        """What the COG is made from (what the layer reads) and whether its pyramid is broken, once its copy and pyramids are done."""
        from .overview_repair import PROPERTY, local_original, repair

        if place_key(original) in {place_key(p) for p in local_copy_io.queue.pending()}:
            return None
        source = overviews_io.local_path(layers[0])
        if not source:
            return None
        keys = {place_key(source), place_key(local_original(source) or source)}
        if keys & {place_key(p) for p in overviews_io.queue.pending() + repair.pending()}:
            return None
        fresh = any(layer.customProperty(PROPERTY) for layer in layers)
        return source, fresh

    def _start(self, original: str, source: str, fresh: bool) -> None:
        self._current, self._source, self._folder, self._closed = original, source, None, False
        options = local_copy_io.current
        busy = local_copy_io.in_use()
        resampling = self.resampling
        name = os.path.basename(original)

        def made_folder(folder: str) -> None:
            self._folder = folder

        def work(task: FunctionTask) -> Outcome:
            return make_cog(original, source, options, resampling, busy, fresh, task.progress, task.isCanceled, made_folder)

        self._task = run_task(f"COG への変換（{name}）", work, lambda outcome: self._ended(outcome, None),
                              lambda error: self._ended(None, error), made_again=True)

    def cancel_all(self) -> None:
        """Stops all (the plugin is unloaded)."""
        self._waiting.clear()
        # Its answer dropped: the queue starts afresh now (a late answer was taken as the next task's).
        abandon(self._task)
        self._task, self._current, self._source, self._folder, self._closed = None, None, None, None, False
        if self._timer is not None:
            self._timer.stop()
        throttle.detach()
        self.message_bar = None

    def _ended(self, outcome: Optional[Outcome], error: Optional[str]) -> None:
        original, self._current, self._task = self._current, None, None
        self._source = self._folder = None
        closed, self._closed = self._closed, False
        name = os.path.basename(original or "")
        bar = self.message_bar
        try:
            made = outcome is not None and outcome.kind == MADE
            # Stopped because the image was closed (tick): nothing is wrong with it, it is made when opened again
            # (as one closed while it waited). One the person stopped, or that could not be made, is not tried again.
            if original and not made and not (closed and outcome is None and error == "取消"):
                self._give_up(original, outcome.kind if outcome is not None else (error or "失敗"))
            switched = switch_layers(outcome.original, outcome.cog) if made else []
            if switched:
                self._switched += 1
            elif made:
                _log(f"{name} の COG は作成済みだが、その画像のレイヤーはすでに閉じた状態（次に開くときに使用）")
            if error is not None:
                _log(f"{name} の COG への変換が未完了: {error}",
                     Qgis.MessageLevel.Info if error == "取消" else Qgis.MessageLevel.Warning)
                if error != "取消" and bar is not None:
                    bar.pushMessage(TITLE, f"{name} は COG に変換不可（元の画像を表示。QGIS の再起動まで変換しない）: {error}",
                                    Qgis.MessageLevel.Warning, 10)
            if self.finished is not None:
                self.finished(outcome, error)
        finally:
            if self._waiting:
                self._start_timer()
            else:
                self._tell()

    def _tell(self) -> None:
        """Once nothing is waiting: how many images are now read from their COGs."""
        if self.pending() or not (self._switched or self._reused):
            return
        n, again, self._switched, self._reused = self._switched, self._reused, 0, 0
        if self.message_bar is None:
            return
        if n:
            text = (f"{n + again} 枚の画像を COG に変換して表示（拡大しての描画が速くなる。元の画像は変更なし。"
                    f"{'QGIS を閉じると消去' if local_copy_io.current.location == 'temp' else '次回も使用'}）")
        else:
            text = f"{again} 枚の画像を作成済みの COG で表示（元の画像は変更なし）"
        self.message_bar.pushMessage(TITLE, text, Qgis.MessageLevel.Info, 5)


#: The plugin's queue.
queue = CogQueue()
