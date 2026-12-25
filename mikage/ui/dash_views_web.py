"""
ダッシュボードの表示 (core/dash_views) in QGIS: what the 表示 parts of the 統合データ分析 page's
dashboards need of MIKAGE (ViewEnv).

* The page's requests come in threads of the page's server. Reads of the tables and files run
  there, as in a task; what only QGIS has (the image open, the selection, the map's extent, the
  docks' state) is read on QGIS's main thread (LOOKS, `MainThread`) and waited for a while.
* The person, the settings, the sign-in and the roles are the 入力's (ui/dash_inputs_web.py):
  the same MIKAGE user, the same roles (担当).
"""
from __future__ import annotations

from typing import Any, Callable

from ..core.dash_views import Views
from ..core.dash_views.common import FoundImage, ViewError
from .dash_inputs_web import WAIT_S, DashInputsWeb


def _image_layers(env: "DashViewsWeb", value: dict) -> list[dict]:
    """
    画像を見る: the project's images open now (GDAL rasters, top of the layer tree first): the layer, its name, the
    catalog's image id and 機密区分, its time (ms, as 観測記録 reads it), the file GDAL draws (a moved image's VRT, a complex
    image's amplitude VRT: what the map shows) and its 画像補正 (the layer's settings JSON, "" without).
    """
    from qgis.core import QgsProject, QgsProviderRegistry, QgsRasterLayer

    from ..qgis_io.enhance_renderer import PROPERTY as ENHANCE
    from ..qgis_io.obs_images import IMAGE_ID, image_level, observed_image

    project = QgsProject.instance()
    order = {layer_id: i for i, layer_id in enumerate(project.layerTreeRoot().findLayerIds())}
    out = []
    for layer in sorted(project.mapLayers().values(), key=lambda x: order.get(x.id(), len(order))):
        if not isinstance(layer, QgsRasterLayer) or not layer.isValid() or layer.providerType() != "gdal":
            continue
        path = str(QgsProviderRegistry.instance().decodeUri("gdal", layer.source()).get("path") or "")
        if not path:
            continue
        try:
            time = observed_image(layer).time
        except Exception:  # noqa: BLE001 (listed without its time)
            time = None
        out.append({"layer": layer.id(), "name": layer.name(), "image": str(layer.customProperty(IMAGE_ID) or ""), "level": image_level(layer), "time": time,
                    "path": path, "enhance": str(layer.customProperty(ENHANCE) or "")})
    return out


#: What QGIS has now, read on its main thread for a part (Ask.qgis): name → fn(env, value). One line
#: each, under the heading of the parts that ask it.
LOOKS: dict[str, Callable[["DashViewsWeb", dict], Any]] = {
    # MIKAGE とのつながり（連動・分担・通知・接続）
    "follow": lambda env, value: _follow(env),

    # 撮像計画

    # 画像と地図
    "image_layers": _image_layers,

    # 観測記録と基礎情報

    # 見せ方
}


def _follow(env: "DashViewsWeb") -> dict:
    """MIKAGE と連動 (core/dash_views/follow.py): the image 観測記録 records on, the records chosen in its list, the map's view."""
    from ..core.dash_views.follow import MOST
    from ..qgis_io.geometry import view_box

    dock = env.ports.observations() if env.ports is not None else None
    book = getattr(dock, "book", None) if dock is not None else None
    image = getattr(book, "current", None) if book is not None else None
    chosen = dock.selected_records() if dock is not None and book is not None else []
    box = view_box(env.iface.mapCanvas()) if env.iface is not None else None
    return {
        "image": {"id": image.id, "name": image.name, "time": image.time, "satellite": getattr(image, "satellite", ""),
                  "level": getattr(image, "level", "")} if image is not None else None,
        "records": [{"id": o.id, "image": o.image_id, "level": o.level} for o in chosen[:MOST]],
        "extent": None if box is None or box.isNull() else [box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()],
    }


class DashViewsWeb:
    """
    The ViewEnv of a plugin (core/dash_views/common.py): the 入力's env for the person, the settings,
    the sign-in and the roles (`inputs`: ui/dash_inputs_web.DashInputsWeb), its docks (`ports`) and
    QGIS's main thread. `views`: the page's addresses.
    """

    def __init__(self, inputs: DashInputsWeb):
        self._inputs = inputs
        self.iface, self.context, self.main = inputs.iface, inputs.context, inputs.main
        self.views = Views(self)

    @property
    def ports(self) -> Any:
        """MIKAGE's docks (ui/ports.Ports; None once the plugin unloaded)."""
        return self._inputs.ports

    # ---- ViewEnv -----------------------------------------------------------------------------------

    def ready(self):
        return self._inputs.ready()

    def config(self) -> Any:
        return self._inputs.config()

    def client(self) -> Any:
        return self._inputs.client()

    def user(self) -> str:
        return self._inputs.user()

    def names(self) -> list[str]:
        return self._inputs.names()

    def allows(self, feature: str) -> bool:
        return self._inputs.allows(feature)

    def fetch(self, url: str) -> bytes:
        """A file or feed through MIKAGE's network (its sign-in for the address, its proxy)."""
        from ..qgis_io import settings
        from ..qgis_io.network import get_bytes

        return get_bytes(url, settings.auth_for(url))

    def image(self, image_id: str) -> FoundImage:
        """An image of the catalogs by its id, its files where 画像カタログ's 「開く」 finds them (no window: a folder not chosen yet is told)."""
        import os

        from ..core.catalog.api import PathError
        from ..core.dash_views.images import image_of
        from ..qgis_io.catalog_io import record_files

        context = self.context

        def files(record, catalog) -> list:
            try:
                where = record_files(record, catalog, list(context.config.path_mappings), context.known_names())
            except PathError as error:
                raise ViewError(str(error)) from None
            if not where.files:
                return [(where.place, os.path.basename(where.place.split("?")[0].rstrip("/\\")) or where.place)]
            return [(os.path.join(where.place, *rel.split("/")), rel) for rel in where.files]

        config = context.config
        return image_of(list(config.image_catalogs) if config is not None else [], self.client(), image_id, files)

    def qgis(self, name: str, value: dict) -> Any:
        look = LOOKS.get(name)
        if look is None:
            raise ViewError(f"QGIS の表示が不明: {name}")
        if self.ports is None:
            raise ViewError("MIKAGE を終了中")
        late = object()
        found = self.main.call(lambda: look(self, value), WAIT_S, late=late)
        if found is late:
            raise ViewError("QGIS の応答待ちのまま（QGIS の画面を確認）")
        return found


__all__ = ["LOOKS", "DashViewsWeb"]
