"""The named areas the reference info and area cases are read against, and the layer they are saved in."""
from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.named_areas import NamedAreaSettings, OrgArea
from mikage.core.obs.alerts import DEFAULT_PLACE_FIELDS
from mikage.tests.fake_esri import FakeEsri, FakeLayer

from .common import Draw

AREAS = "https://x/arcgis/rest/services/Alerts/FeatureServer/3"
S, N, D = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeDate"


def ring(w: float, s: float, size: float = 0.1) -> list:
    return [[w, s], [w, s + size], [w + size, s + size], [w + size, s], [w, s]]


#: Two areas of one name (one no longer active), one without a 管理番号, two of one 管理番号.
THERE = (
    OrgArea(1, "NA-000001", "東京湾", "地名", "とうきょうわん", ("江戸湾", "Tokyo Bay"), kind="海域", rings=[ring(139.7, 35.2, 0.4)]),
    OrgArea(2, "NA-000101", "横須賀港", "両方", "よこすかこう", ("横須賀",), kind="港", country="JP", category="PORT", parent="NA-000001", priority=300,
            owner_group="第1班", color="#ff0000", name_en="Yokosuka", note="覚え", rings=[ring(139.6, 35.2)]),
    OrgArea(3, "", "長浦港", "関心地域", category="NAVAL", rings=[ring(139.65, 35.3), ring(139.8, 35.3)]),
    OrgArea(4, "NA-000004", "大島", "地名", rings=[ring(139.3, 34.7)]), OrgArea(5, "NA-000005", "大島", "関心地域", rings=[]),
    OrgArea(6, "NA-000006", "横須賀市", "地名", active=False), OrgArea(7, "NA-000006", "呉港", "両方", active=False, rings=[ring(132.5, 34.2)]),
    OrgArea(8, "NA-000008", "呉港", "地名", aliases=("呉",), rings=None),
)


def there(d: Draw, share: float = 0.85) -> list[OrgArea]:
    """The areas read: most of them, the shapes of some not read."""
    return [replace(a, rings=None if d.chance(0.15) else a.rings) for a in d.some(THERE, share)]


class Server(FakeEsri):
    """
    The fake server; with `refuses`, it does not take the last of every so many rows written at once; `silent`, it says
    nothing of what became of the rows.
    """

    refuses, silent = 0, False

    def answer(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        if self.silent and url.endswith("/applyEdits"):
            return {}
        if not self.refuses or not url.endswith("/applyEdits"):
            return super().answer(url, form)
        taken: dict[str, str] = {}
        for kind in ("adds", "updates"):
            if form.get(kind):
                taken[kind] = json.dumps([r for i, r in enumerate(json.loads(form[kind])) if (i + 1) % self.refuses])
        answer = super().answer(url, {**form, **taken})
        for kind, results in (("adds", "addResults"), ("updates", "updateResults")):
            rows = iter(answer[results])
            no = {"success": False, "error": {"code": 1003, "description": "書き込み不可"}}
            answer[results] = [next(rows) if (i + 1) % self.refuses else no for i in range(len(json.loads(form.get(kind) or "[]")))]
        return answer


def layer_of(server: Server, url: str, types: dict[str, str], lengths: dict[str, int], geometry: str) -> FakeLayer:
    """An empty layer of the server, its texts' lengths said."""
    layer = server.add_layer(url, FakeLayer(types, geometry))
    layer.extra["fields"] = [{"name": n, "type": t, **({"length": lengths[n]} if n in lengths else {})} for n, t in layer.types.items()]
    return layer


def area_server(areas: list[OrgArea], kinds: bool, refuses: int = 0) -> tuple[EsriClient, NamedAreaSettings, FakeLayer]:
    """A named area layer holding the areas: its client, its settings (with the 種類 or without) and the layer."""
    server, f = Server(), DEFAULT_PLACE_FIELDS
    server.refuses = refuses
    layer = layer_of(server, AREAS, {**{v: S for v in f.values()}, "ACTIVE": N, "PRIORITY": N}, {}, "esriGeometryPolygon")
    for a in areas:
        layer.next = a.oid
        layer.add({f["name"]: a.name, f["id"]: a.id or None, f["use"]: a.use, f["kana"]: a.kana or None, f["alias"]: ", ".join(a.aliases) or None,
                   f["kind"]: a.kind or None, f["category"]: a.category or None, f["country"]: a.country or None, f["parent"]: a.parent or None,
                   f["ownerGroup"]: a.owner_group or None, f["priority"]: a.priority, f["color"]: a.color or None, f["note"]: a.note or None,
                   f["nameEn"]: a.name_en or None, f["active"]: int(a.active)}, {"rings": a.rings or []})
    layer.next = 20
    more: dict[str, Any] = {"kinds": [{"name": "港", "en": "Port"}, {"name": "海域", "en": "Sea"}, "施設"]} if kinds else {}
    config, problems = parse_config({"namedAreas": {"url": AREAS, **more}})
    assert problems == [] and config.named_areas is not None
    return EsriClient(server), config.named_areas, layer
