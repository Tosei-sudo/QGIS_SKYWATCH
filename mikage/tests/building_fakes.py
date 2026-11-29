"""
The training sample's building tables (core/training/sample.py `Sight`: the
ledger, its changes, 3D, area links, openings and targets) on a FakeEsri, for
the tests of the ledger (core/buildings.py), 見通し and the 「建物」 dock.
"""
from typing import Optional

from mikage.core.training import sample
from mikage.tests.fake_esri import FakeEsri, FakeLayer

REST = "https://example.com/arcgis/rest/services/Sight/FeatureServer"

#: The sample's types as the service's.
TYPES = {"string": "esriFieldTypeString", "integer": "esriFieldTypeInteger", "double": "esriFieldTypeDouble",
         "date": "esriFieldTypeDate", "smallinteger": "esriFieldTypeSmallInteger"}

#: The layers by their number in the sample's service: its rows' key, its fields, its geometry.
LAYERS = {
    0: ("openings", sample.SIGHT_OPENING_FIELDS, "esriGeometryPolyline"),
    1: ("targets", sample.SIGHT_TARGET_FIELDS, "esriGeometryPoint"),
    2: ("buildings", sample.BUILDING_FIELDS, "esriGeometryPolygon"),
    3: ("buildings3d", sample.BUILDING3D_FIELDS, "esriGeometryMultiPatch"),
    4: ("areaLinks", sample.AREA_LINK_FIELDS, "esriGeometryNone"),
    5: ("changes", sample.BUILDING_CHANGE_FIELDS, "esriGeometryPolygon"),
}


def _types(fields: dict) -> dict[str, str]:
    out = {}
    for name, spec in {**fields, **sample.EDIT_FIELDS}.items():
        kind = spec["type"] if isinstance(spec, dict) else spec
        out[name] = TYPES[kind]
    return out


def add_building_layers(fake: FakeEsri, now: int = 0, rest: str = REST, rows: bool = True, only: Optional[set] = None) -> dict:
    """The sample's layers `only` (all without) at `rest`/<n>, with their sample rows; the rows by key."""
    sample_rows = sample.sight_features(now)
    for n, (key, fields, geometry) in LAYERS.items():
        if only is not None and n not in only:
            continue
        layer = FakeLayer(_types(fields), geometry)
        fake.add_layer(f"{rest}/{n}", layer)
        if rows:
            for f in sample_rows[key]:
                layer.add(dict(f["attributes"]), f.get("geometry"))
    return sample_rows


def buildings_config(rest: str = REST) -> dict:
    """The settings file's `buildings` and `sight` for the layers above (as the sample's config)."""
    return {"buildings": {"url": f"{rest}/2", "changes": f"{rest}/5", "threeD": f"{rest}/3", "areaLinks": f"{rest}/4",
                          "openings": f"{rest}/0"},
            "sight": {"targets": f"{rest}/1"}}
