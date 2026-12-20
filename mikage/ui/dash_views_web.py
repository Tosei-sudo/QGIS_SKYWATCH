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
from ..core.dash_views.common import ViewError
from .dash_inputs_web import WAIT_S, DashInputsWeb

#: What QGIS has now, read on its main thread for a part (Ask.qgis): name → fn(env, value). One line
#: each, under the heading of the parts that ask it.
LOOKS: dict[str, Callable[["DashViewsWeb", dict], Any]] = {
    # MIKAGE とのつながり（連動・分担・通知・接続）
    "follow": lambda env, value: _follow(env),

    # 撮像計画

    # 画像と地図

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
        "image": {"id": image.id, "name": image.name, "time": image.time, "satellite": getattr(image, "satellite", "")} if image is not None else None,
        "records": [{"id": o.id, "image": o.image_id} for o in chosen[:MOST]],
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
