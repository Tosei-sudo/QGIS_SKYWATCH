"""
What 「不具合・要望の連絡」 (ui/ticket_dock) and 通知 ▸ チケット (ui/ticket_feed.py) take from QGIS: the desk of tickets
(core/tickets, the same one 統合データ分析's page asks through its 入力の窓口), and what goes with a report: the versions,
the image open, the last operations of 監査ログ and the picture of QGIS's window.
"""
from __future__ import annotations

import os
import platform
from datetime import datetime
from typing import Optional

from qgis.core import Qgis
from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
from qgis.PyQt.QtWidgets import QWidget

from ..core import audit, classification, edition, edit_stamp
from ..core.feedback import last_operations
from . import training_io

#: A picture larger than this as PNG (a satellite image fills the window) goes as JPEG.
PNG_BYTES = 3_000_000
JPEG_QUALITY = 88
#: What the desk keeps for a moment between two questions (the people, the projects' choices; its keys name the person and the tables).
_kept: dict = {}


def usable(context) -> bool:
    """Whether チケット管理 is in the settings file, and this is not practice (練習モード・練習版: nothing sent from there)."""
    return (context is not None and context.config is not None and getattr(context.config, "tickets", None) is not None
            and not edition.training_only() and training_io.active() is None)


def feedback_project(context) -> str:
    """The project 「不具合・要望の連絡」 writes to (`tickets.feedbackProject`), "" while it cannot be used."""
    return context.config.tickets.feedback_project if usable(context) else ""


def desk_of(context):
    """The desk of tickets (core/tickets TicketDesk) as the signed-in person's; its methods are called in tasks."""
    from ..core.tickets.api import TicketDesk
    from .row_files import RowFiles

    return TicketDesk(context.esri(), context.config, edit_stamp.user_name(), context.item.is_developer(), RowFiles(), _kept)


def versions(plugin_version: str) -> dict:
    """This MIKAGE's, QGIS's and the system's versions, as `core/feedback.context_of` takes them."""
    system = f"{platform.system()} {platform.release()} ({platform.version()})" if platform.system() == "Windows" else platform.platform()
    return {"version": plugin_version, "qgis": Qgis.version(), "system": system}


def open_image(layer) -> Optional[tuple[str, str]]:
    """The image the active layer shows: (its id, its name); None for no image (a map, a vector layer, none)."""
    from qgis.core import QgsRasterLayer

    from .listed_layers import listed_image_of
    from .obs_images import IMAGE_ID, file_name, is_image_layer

    if layer is None:
        return None
    listed = listed_image_of(layer)
    if listed is not None:
        return listed, layer.name() or listed
    if not isinstance(layer, QgsRasterLayer) or not is_image_layer(layer):
        return None
    image_id = str(layer.customProperty(IMAGE_ID) or "") or file_name(layer)
    return image_id, layer.name() or image_id


def operations() -> list[str]:
    """The last operations of this QGIS in 監査ログ (`core/feedback.last_operations`); [] while none is kept."""
    log = audit.current()
    return last_operations(log.folder, session=log.session) if log is not None and log.settings.enabled else []


def picture_of(window: QWidget) -> Optional[tuple[str, str, bytes, str]]:
    """QGIS's window as it is now: (the file's name, with the screen's 機密区分 before it, its type, its bytes, that 区分)."""
    pixmap = window.grab()
    if pixmap.isNull():
        return None
    name = datetime.now().strftime("画面_%Y%m%d_%H%M%S")
    kind, data = "png", _bytes(pixmap, "PNG", -1)
    if len(data) > PNG_BYTES:
        kind, data = "jpg", _bytes(pixmap, "JPEG", JPEG_QUALITY)
    level = classification.screen()
    return classification.file_name(f"{name}.{kind}", level), "image/png" if kind == "png" else "image/jpeg", data, level.value if level is not None else ""


def image_bytes(image) -> bytes:
    """A QImage (pasted) as PNG."""
    return _bytes(image, "PNG", -1)


def _bytes(picture, kind: str, quality: int) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    picture.save(buffer, kind, quality)
    buffer.close()
    return bytes(data)


def write_file(path: str, data: bytes, level: str = "") -> None:
    """A ticket's file saved where the person chose, told to 監査ログ (`level`: its ticket's 機密区分)."""
    with open(path, "wb") as f:
        f.write(data)
    audit.record("export", "ticket-file", os.path.basename(path), file=path, detail=classification.detail(classification.of_items("ticket-file", [level])))
