"""MIKAGE (folder and plugin id `mikage`): a QGIS plugin.

The `core` package is plain Python (no Qt, no QGIS) and is tested with pytest
alone; `qgis_io` and `ui` hold the QGIS side.
"""


def classFactory(iface):  # noqa: N802 (QGIS's name)
    from .core.preload import StartupClock

    clock = StartupClock()
    # Python's garbage collection less often from here (as while the plugin runs): the plugin's 700 modules are all kept,
    # and Python walked through them 238 times while reading them (80 ms).
    from .qgis_io import tasks

    tasks.collect_less_often()
    # First of all, before QGIS opens any image: GDAL reads where to put the .ovr of read-only folders once.
    try:
        from .qgis_io.overviews_io import start_cache

        start_cache()
    except Exception:  # noqa: BLE001 (never keeps the plugin from loading)
        pass
    # 地図の描画を速くする設定: GDAL's threads and block cache in this QGIS, before any image is opened (qgis_io/raster_speed.py).
    try:
        from .qgis_io import raster_speed

        raster_speed.apply_gdal()
    except Exception:  # noqa: BLE001
        pass
    from .plugin import MikagePlugin

    clock.step("プラグインの読み込み")
    plugin = MikagePlugin(iface)
    plugin.clock = clock
    return plugin
