"""
The thumbnails of 新着画像: fetched from the address the catalog's `thumbnail` pattern gives (through QGIS's network with
the authentication configuration chosen for that address, or read from a share) and kept as files in the profile
(`settings.thumbnail_folder`). The page asks for those in view (ui/feed_web.py).
"""
from __future__ import annotations

import hashlib
import os
from typing import Optional

from qgis.PyQt.QtCore import QUrl, Qt
from qgis.PyQt.QtGui import QImage

from ..core import errors
from ..core.catalog.api import is_address

#: The largest thumbnail kept as it came (larger ones are made smaller first).
MAX_SIDE = 1024
#: A file larger than this is not read as a thumbnail (a whole image by mistake).
MAX_BYTES = 30 * 1024 * 1024
#: The thumbnails kept: at most this many files and bytes (the least recently used go first).
KEEP_FILES = 3000
KEEP_BYTES = 300 * 1024 * 1024


def cache_path(folder: str, address: str) -> str:
    """The file a thumbnail is kept in (by its address, so a pattern changed fetches anew)."""
    return os.path.join(folder, hashlib.sha1(address.encode("utf-8")).hexdigest() + ".png")


def cached(folder: str, address: str) -> Optional[str]:
    """The kept file of a thumbnail, its time touched (kept longer); None when not kept."""
    path = cache_path(folder, address)
    if not os.path.isfile(path):
        return None
    try:
        os.utime(path)
    except OSError:
        pass
    return path


def _read(address: str, authcfg: Optional[str]) -> bytes:
    if is_address(address):
        from .network import get_bytes

        return get_bytes(address, authcfg)
    path = QUrl(address).toLocalFile() if address.lower().startswith("file:") else address
    if not os.path.isfile(path):
        raise errors.Failed(code="E401", detail=path)
    size = os.path.getsize(path)
    if size > MAX_BYTES:
        raise errors.Failed(f"ファイルが過大（{size // (1024 * 1024)} MB。サムネイルは {MAX_BYTES // (1024 * 1024)} MB まで）", code="E406")
    with open(path, "rb") as f:
        return f.read()


def fetch(folder: str, address: str, authcfg: Optional[str] = None) -> str:
    """Fetches a thumbnail (in a task) and keeps it; the kept file. Raises with the reason when it is not an image."""
    data = _read(address, authcfg)
    image = QImage()
    if not image.loadFromData(data):
        head = data[:200].decode("utf-8", "replace").strip()
        said = "サーバーの答え: " + head[:80] if head.startswith(("{", "<")) else ""
        raise errors.Failed("画像として読み込み不可", code="E503", detail=said)
    if max(image.width(), image.height()) > MAX_SIDE:
        image = image.scaled(MAX_SIDE, MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    os.makedirs(folder, exist_ok=True)
    path = cache_path(folder, address)
    temporary = path + ".part"
    if not image.save(temporary, "PNG"):
        raise errors.FileFailed("サムネイルは保存不可", code="E402", detail=folder)
    os.replace(temporary, path)
    return path


def prune(folder: str, keep_files: int = KEEP_FILES, keep_bytes: int = KEEP_BYTES) -> int:
    """The least recently used thumbnails removed past the limits; how many."""
    try:
        entries = [e for e in os.scandir(folder) if e.is_file() and e.name.endswith(".png")]
    except OSError:
        return 0
    entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    total, removed = 0, 0
    for i, e in enumerate(entries):
        total += e.stat().st_size
        if i >= keep_files or total > keep_bytes:
            try:
                os.remove(e.path)
                removed += 1
            except OSError:
                pass
    return removed
