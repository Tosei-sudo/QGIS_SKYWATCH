"""
画像の画素を読むためのプロバイダー (2026-12-16): a provider of its own for
reading a raster layer's pixels away from its renderer (in a task, in any
thread): the observation dock's image gaps (画像の欠け), the 画像補正's
histogram and group range, 着色's histogram, クイックパンシャープン.

QGIS 3.34's `dataProvider().clone()` of a GDAL layer, once the clone has
read pixels, keeps the file open (and its .ovr) after the clone and the
layer are both gone, until QGIS closes: the clone's GDAL handles are kept for
the layer's provider to use again, and never closed (found by the Windows
check of the 2026-12-16 sequence audit: on Windows a file open cannot be
deleted, renamed nor replaced, so an image closed in MIKAGE kept its local
copy from being deleted and its broken pyramid from being replaced).

`reader(layer)` makes a new provider from the layer's source, with what the
layer's provider was told beyond its source (no-data values, the provider's
resampling): the same pixels where the layer lies now (位置ずらし and クイック
幾何補正 point the layer at a VRT; QGIS places a GCP or RPC image itself), and
its file closed when it is deleted. A layer of another provider (WMS…) is
cloned as before.
"""
from __future__ import annotations

from qgis.core import QgsDataProvider, QgsProject, QgsProviderRegistry, QgsRasterDataProvider, QgsRasterLayer


def reader(layer: QgsRasterLayer) -> QgsRasterDataProvider:
    """A provider of the layer's pixels of its own (Python owns it: its file closed when it is let go of)."""
    provider = layer.dataProvider()
    if layer.providerType() != "gdal":
        return provider.clone()
    options = QgsDataProvider.ProviderOptions()
    options.transformContext = QgsProject.instance().transformContext()
    fresh = QgsProviderRegistry.instance().createProvider("gdal", layer.source(), options)
    if fresh is None or not fresh.isValid() or fresh.bandCount() != provider.bandCount():
        return provider.clone()
    for band in range(1, provider.bandCount() + 1):
        fresh.setUseSourceNoDataValue(band, provider.useSourceNoDataValue(band))
        fresh.setUserNoDataValue(band, provider.userNoDataValues(band))
    hint = QgsRasterDataProvider.ProviderCapability.ProviderHintCanPerformProviderResampling
    if provider.providerCapabilities() & hint and fresh.providerCapabilities() & hint:
        fresh.enableProviderResampling(provider.isProviderResamplingEnabled())
        fresh.setZoomedInResamplingMethod(provider.zoomedInResamplingMethod())
        fresh.setZoomedOutResamplingMethod(provider.zoomedOutResamplingMethod())
        fresh.setMaxOversampling(provider.maxOversampling())
    return fresh
