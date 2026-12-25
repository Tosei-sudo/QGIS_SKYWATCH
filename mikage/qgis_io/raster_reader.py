"""
画像の画素を読むためのプロバイダー (2026-12-16): a provider of its own for
reading a raster layer's pixels away from its renderer (in a task, in any
thread): the observation dock's image gaps (画像の欠け), the 画像補正's
histogram and group range, 着色's histogram, クイックパンシャープン.

QGIS 3.34's `dataProvider().clone()`, once it has read pixels, keeps the
file open (and its .ovr) after the layer is gone, until QGIS closes: unlike
QGIS's other clones it is not Python's, and nothing ever deletes it (found by
the Windows check of the 2026-12-16 sequence audit: on Windows a file open
cannot be deleted, renamed nor replaced, so an image closed in MIKAGE kept its
local copy from being deleted and its broken pyramid from being replaced).
Even one that never reads does so now and then: it takes over a file that a
drawing of the layer has just left for the next one (a turned map's spare
copies: one image in ten or so stayed open, 2026-12-26). `copied` makes a
clone Python's.

`reader(layer)` (`reader_later`: when first read) makes a new provider from the layer's source, with what the
layer's provider was told beyond its source (no-data values, the provider's
resampling): the same pixels where the layer lies now (位置ずらし and クイック
幾何補正 point the layer at a VRT; QGIS places a GCP or RPC image itself), and
its file closed when it is deleted. A layer of another provider (WMS…) is
cloned as before.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication
from qgis.core import QgsDataProvider, QgsProject, QgsProviderRegistry, QgsRasterDataProvider, QgsRasterLayer


def everyones(provider: QgsRasterDataProvider) -> QgsRasterDataProvider:
    """
    A provider made in a thread, to be read in others and let go of in any: it belongs to the main thread from here on.
    (PyQt deletes a QObject at once only in its own thread, else asks that thread to: one of a thread that has ended, or
    of none, was never deleted and kept the image's file open, 2026-12-22.)
    """
    main = QCoreApplication.instance().thread()
    if provider.thread() is not main:
        provider.moveToThread(main)
    return provider


def copied(provider: QgsRasterDataProvider) -> QgsRasterDataProvider:
    """QGIS's own copy of a provider (main thread), deleted when Python lets go of it, in any thread."""
    copy = provider.clone()
    if not sip.ispyowned(copy):
        sip.transferback(copy)
    return copy


def no_data_of(provider: QgsRasterDataProvider) -> list[tuple]:
    """What counts as no data in each band, as the layer was told: (its file's value used, the values added)."""
    return [(provider.useSourceNoDataValue(band), provider.userNoDataValues(band)) for band in range(1, provider.bandCount() + 1)]


def give_no_data(provider: Optional[QgsRasterDataProvider], kept: list[tuple]) -> None:
    """
    `no_data_of` given to another provider of the same image: QGIS drops it when a layer is pointed at another file.
    Nothing when its bands are not the same.
    """
    if provider is None or provider.bandCount() != len(kept):
        return
    for band, (use_source, values) in enumerate(kept, 1):
        if provider.useSourceNoDataValue(band) != use_source:
            provider.setUseSourceNoDataValue(band, use_source)
        if provider.userNoDataValues(band) != values:
            provider.setUserNoDataValue(band, values)


def reader(layer: QgsRasterLayer) -> QgsRasterDataProvider:
    """A provider of the layer's pixels of its own (Python owns it: its file closed when it is let go of)."""
    return _made(layer)() or copied(layer.dataProvider())


def reader_later(layer: QgsRasterLayer) -> Callable[[], Optional[QgsRasterDataProvider]]:
    """
    `reader`, its file opened only when what is returned is called, in any thread (opening it again from a share
    stopped the screen for each image added: 40–130 ms, 2026-12-22); that gives None when it cannot be opened.
    """
    if layer.providerType() != "gdal":
        clone = copied(layer.dataProvider())
        return lambda: clone
    return _made(layer)


def _made(layer: QgsRasterLayer) -> Callable[[], Optional[QgsRasterDataProvider]]:
    """What makes the layer's reader, holding all it needs of the layer as it is now."""
    provider = layer.dataProvider()
    if layer.providerType() != "gdal":
        return lambda: None
    source, count = layer.source(), provider.bandCount()
    options = QgsDataProvider.ProviderOptions()
    options.transformContext = QgsProject.instance().transformContext()
    no_data = no_data_of(provider)
    hint = QgsRasterDataProvider.ProviderCapability.ProviderHintCanPerformProviderResampling
    resampling = (provider.isProviderResamplingEnabled(), provider.zoomedInResamplingMethod(), provider.zoomedOutResamplingMethod(),
                  provider.maxOversampling()) if provider.providerCapabilities() & hint else None

    def make() -> Optional[QgsRasterDataProvider]:
        fresh = QgsProviderRegistry.instance().createProvider("gdal", source, options)
        if fresh is None or not fresh.isValid() or fresh.bandCount() != count:
            return None
        give_no_data(fresh, no_data)
        if resampling is not None and fresh.providerCapabilities() & hint:
            enabled, zoomed_in, zoomed_out, oversampling = resampling
            fresh.enableProviderResampling(enabled)
            fresh.setZoomedInResamplingMethod(zoomed_in)
            fresh.setZoomedOutResamplingMethod(zoomed_out)
            fresh.setMaxOversampling(oversampling)
        return everyones(fresh)

    return make
