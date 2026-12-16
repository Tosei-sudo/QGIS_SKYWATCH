"""
裏で COG に変換して描画を速くする (`localCopy.cog`). tsudo, 2026-12-16:
「最初は生画像を表示しつつオーバービューでやりながら、裏でCOGに変換してて、
作り終わったらそっちに切り替えってできないかな。ただ、生画像の描画に影響を及ぼさ
ない程度に裏で」.

An image slow to draw (in strips, one huge block, JPEG 2000…) is shown as it
is first (with its pyramid, built as before), and made into a COG (tiles of
512 × 512 and its pyramid inside, ZSTD) on this PC in the background, beside
the copies (localCopy: the same folder, room and clearing); once made, its
layers read the COG. Measured (QGIS 3.34, GDAL 3.8, 12000 × 12000 × 3 ×
16 bit in strips of one row with a pyramid, 1700 × 1073 on the screen): a
screen at full resolution 0.39 → 0.13 s on a disk of 500 MB/s, 0.83 →
0.20 s on a share of 110 MB/s; zoomed out the same (the pyramid). The COG
took 5 s (one core, ZSTD level 1, the pyramid taken as it is) and 730 MB.

The image is shown first: the COG waits for the copy (localCopy) and the
pyramids (overviews), is made by GDAL's gdal_translate in a process of its
own (GDAL's cache in QGIS untouched: building pyramids in QGIS slowed its
drawing 2.5 times) at the lowest priority with one core and a small cache,
and is stopped while the map is drawn (measured: drawing at full resolution
0.31 s alone, 0.38 s beside a COG made at normal priority, 0.32 s at the
lowest, 0.31 s stopped while drawing).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable

MB = 1024 ** 2
#: GDAL's drivers of JPEG 2000 (each tile is decoded from wavelets: slow to draw at any block size).
JPEG2000 = {"JP2OpenJPEG", "JP2KAK", "JP2ECW", "JP2MrSID", "JP2Lura", "JPEG2000"}
#: NITF's compressions (its IC field) that are slow to draw: JPEG and JPEG 2000.
NITF_COMPRESSED = {"C3": "JPEG", "M3": "JPEG", "C5": "JPEG", "M5": "JPEG", "C8": "JPEG 2000", "M8": "JPEG 2000"}
#: Drivers never made into a COG: GDAL's own descriptions of other images (位置ずらし, complex SAR shown as
#: amplitude, a pyramid built on this PC: they read images that are made into COGs themselves) and memory.
NOT_IMAGES = {"VRT", "MEM", "WMS", "WMTS", "MBTiles"}
#: A strip at least this wide (pixels) is read whole for any part of it.
STRIP_WIDTH = 1024
#: A block of more pixels than this is decoded whole for any part of it.
BIG_BLOCK = 2048 * 2048
#: The COG's tiles (GDAL's COG default).
TILE = 512


@dataclass(frozen=True)
class Raster:
    """An image as GDAL opens it: what tells whether it is slow to draw."""
    driver: str
    width: int
    height: int
    bands: int
    #: Band 1's block (width, height).
    block: tuple[int, int]
    #: Bytes of one sample.
    sample_bytes: int
    complex: bool = False
    #: NITF's IC (compression), or GTiff's COMPRESSION ('' when none or not known).
    compression: str = ""
    #: The file holds several images (subdatasets: HDF, NITF segments…).
    subdatasets: bool = False

    @property
    def pixel_bytes(self) -> int:
        return self.width * self.height * self.bands * self.sample_bytes


def why_slow(r: Raster) -> str:
    """Why an image is slow to draw ('' when it is not): its format, or its blocks."""
    if r.driver in JPEG2000:
        return "JPEG 2000"
    if r.driver == "NITF" and r.compression.upper() in NITF_COMPRESSED:
        return f"NITF の {NITF_COMPRESSED[r.compression.upper()]} 圧縮"
    bx, by = r.block
    if bx >= r.width and r.width >= STRIP_WIDTH and by < r.height:
        return f"帯状（{by:,} 行ずつ）"
    if bx * by > BIG_BLOCK:
        return f"大きなブロック（{bx:,} × {by:,}）"
    return ""


def why_not(r: Raster, min_mb: int) -> str:
    """Why an image is not made into a COG ('' when it is): as the log says it."""
    if r.driver in NOT_IMAGES:
        return f"{r.driver}（ほかの画像を読む）"
    if r.subdatasets:
        return "複数の画像を含むファイル"
    if r.complex:
        return "複素数の画素"
    if r.pixel_bytes < min_mb * MB:
        return f"小さい（画素 {r.pixel_bytes / MB:,.0f} MB。cogMinMB {min_mb}）"
    if not why_slow(r):
        return "描画の速い形式（タイル）"
    return ""


def room_needed(r: Raster) -> int:
    """The bytes a COG of the image may take at most: its pixels and pyramid (a third more) uncompressed."""
    return r.pixel_bytes * 4 // 3 + MB


def compression(available: Iterable[str]) -> str:
    """The COG's compression: ZSTD (decoded fastest of the lossless ones GDAL has), else DEFLATE."""
    return "ZSTD" if "ZSTD" in set(available) else "DEFLATE"


def file_name(image: str) -> str:
    """The COG's file name: the image's, `.tif` (the files GDAL reads with it, as `.IMD`, keep their names)."""
    stem, ext = os.path.splitext(os.path.basename(image))
    return os.path.basename(image) if ext.lower() in (".tif", ".tiff") else f"{stem or 'image'}.tif"


def translate_args(exe: str, source: str, target: str, compress: str, resampling: str, cache_mb: int = 256) -> list[str]:
    """
    gdal_translate's command line making `target` a COG of `source` (names
    without folders, run in their folder): one core, GDAL's cache small, no
    .aux.xml written or read (the VRT holds what the image's said), the
    pyramid the image has taken as it is (OVERVIEWS AUTO), else built with
    `resampling`.
    """
    args = [exe, "-of", "COG", "-co", f"COMPRESS={compress}"]
    if compress == "ZSTD":
        # Level 1: 5 s against 30 s at GDAL's 9 for 12000² × 3 × 16 bit, 730 against 642 MB, drawn as fast.
        args += ["-co", "LEVEL=1"]
    if compress in ("ZSTD", "DEFLATE", "LZW"):
        args += ["-co", "PREDICTOR=YES"]
    args += ["-co", "NUM_THREADS=1", "-co", "BIGTIFF=IF_SAFER", "-co", f"OVERVIEW_RESAMPLING={resampling}",
             "--config", "GDAL_CACHEMAX", str(int(cache_mb)), "--config", "GDAL_NUM_THREADS", "1",
             "--config", "GDAL_PAM_ENABLED", "NO", source, target]
    return args
