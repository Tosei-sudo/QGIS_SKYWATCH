"""
The layer of an image MIKAGE opens (カタログ, 新着画像): QGIS's raster layer, which hands QGIS MIKAGE's own drawing of
it where that is better (qgis_io/image_draw.py: a turned map, a large image without a pyramid).

QGIS asks a layer for its drawing through a method a plugin can override only in a layer it makes itself: an image
dropped on QGIS or read from a saved project is QGIS's own QgsRasterLayer, drawn as before.
"""
from __future__ import annotations

from qgis.core import Qgis, QgsRasterLayer

from . import image_draw


class ImageLayer(QgsRasterLayer):
    """A GDAL raster layer drawn by MIKAGE where it does better than QGIS (`image_draw.plan`)."""

    def __init__(self, *args):
        super().__init__(*args)
        #: How long its last drawing took (s), as the drawings themselves write.
        self._took = [0.0]
        #: Its file opened several times over, for those drawings.
        self._files = image_draw.Files()

    def createMapRenderer(self, context):  # noqa: N802 (QGIS's name)
        if not image_draw.wanted(context):
            return super().createMapRenderer(context)
        if image_draw.follows_view(self) and not (context.testFlag(Qgis.RenderContextFlag.RenderPreviewJob)
                                                 or context.testFlag(Qgis.RenderContextFlag.Render3DMap)):
            # (最小値・最大値 「表示範囲で更新」: QGIS stretches the colours anew as it makes its own drawing.)
            theirs = super().createMapRenderer(context)
            return image_draw.drawing(self, context, self._files, self._took) or theirs
        return image_draw.drawing(self, context, self._files, self._took) or super().createMapRenderer(context)

    def let_go(self) -> None:
        """Its file closed but for QGIS's own (smooth_read.SmoothRead: read from another file, its pyramid replaced, closed)."""
        self._files.forget()
