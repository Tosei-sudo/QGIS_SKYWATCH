"""
The settings file's `layers`: the layers opened at start, as the viewer
reads them (config.ts `layerOf`), and what each is in QGIS (its provider and
data source). The first entry is the bottom layer. `visible: false` (the
plugin's own; the viewer does not read it) adds the layer unchecked,
`pinned: true` (the plugin's own too) adds it 「一番上に固定」.

An `esri` entry's `layer` is the layer's number (as the viewer writes it,
`"0"` or 0), its name in the service (the plugin's own: looked up in the
service's list, esri_lookup / esri_layer_id), `map` (a map service's whole
map) or `image` (an image service); without it, the URL says (`…/FeatureServer/0`,
`…/MapServer`, `…/ImageServer`).
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit

from .setting import setting

TYPES = ("cog", "file", "wms", "wmts", "wfs", "esri", "ogc-features", "ogc-tiles", "wcs", "ogc-coverage", "xyz")
_SERVICES = ("wms", "wmts", "wfs", "esri", "ogc-features", "ogc-tiles", "wcs", "ogc-coverage")
_URL = re.compile(r"^(https?:)?//|^\.{0,2}/")
#: An Esri service's URL: the service, its kind and the layer's number in it.
_ESRI = re.compile(r"^(?P<service>.*?/(?P<kind>FeatureServer|MapServer|ImageServer))(?:/(?P<id>\d+))?/*$", re.IGNORECASE)


@dataclass
class StartupLayer:
    type: str
    url: str
    #: The layer name (WMS, WMTS, WFS, OGC API), number or name (Esri) or collection ("*": the whole dataset).
    layer: str = ""
    matrix_set: str = ""
    format: str = ""
    #: OGC API – Features, WCS, OGC API – Coverages: west, south, east, north (degrees).
    bbox: Optional[list[float]] = None
    #: OGC API – Features: the condition.
    filter: str = ""
    #: Esri image and map services: the display rule (as serviceRules), kept as written.
    settings: dict[str, Any] = field(default_factory=dict)
    #: False: added unchecked in the layer tree (hidden until checked).
    visible: bool = True
    #: True: added 「一番上に固定」 (always at the top of the layer tree, qgis_io/pinned_layers.py).
    pinned: bool = False


def startup_layer_of(value: Any, problems: list[str], index: int) -> Optional[StartupLayer]:
    """One entry of `layers` (the viewer's messages)."""
    if not isinstance(value, dict):
        problems.append(f"layers[{index}] はオブジェクトで指定")
        return None
    kind, url, layer = value.get("type"), value.get("url"), value.get("layer")
    if not isinstance(url, str) or not _URL.search(url):
        problems.append(f"layers[{index}] に url（http(s) か相対パス）なし")
        return None
    shown = value.get("visible", True)
    if not isinstance(shown, bool):
        problems.append(f"layers[{index}].visible は true か false で指定")
        shown = True
    pinned = value.get("pinned", False)
    if not isinstance(pinned, bool):
        problems.append(f"layers[{index}].pinned は true か false で指定")
        pinned = False
    if kind in ("cog", "file"):
        return StartupLayer(kind, url, visible=shown, pinned=pinned)
    if kind == "xyz":
        return StartupLayer(kind, url, "tiles", visible=shown, pinned=pinned)
    if kind == "esri":
        # The number as a number too, and none when the URL says which (as an ArcGIS layer's URL is copied).
        if isinstance(layer, int) and not isinstance(layer, bool):
            layer = str(layer)
        layer = layer.strip() if isinstance(layer, str) else ""
        if not layer:
            layer = _esri_layer_in(url)
            if not layer:
                problems.append(f"layers[{index}] に layer（esri はレイヤー番号か名前。URL を …/FeatureServer/0 にしても可）なし")
                return None
    if isinstance(kind, str) and kind in _SERVICES:
        bbox = value.get("bbox")
        box = None
        if (isinstance(bbox, list) and len(bbox) == 4 and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in bbox)
                and bbox[0] <= bbox[2] and bbox[1] <= bbox[3]):
            box = [float(n) for n in bbox]
        if bbox is not None and box is None:
            problems.append(f"layers[{index}].bbox は [西, 南, 東, 北]（度）の 4 つの数で指定")
        if not isinstance(layer, str) or not layer:
            problems.append(f"layers[{index}] に layer（レイヤー名）なし")
            return None
        settings = value.get("settings")
        return StartupLayer(
            kind, url, layer,
            matrix_set=value["matrixSet"] if isinstance(value.get("matrixSet"), str) else "",
            format=value["format"] if isinstance(value.get("format"), str) else "",
            bbox=box,
            filter=value["filter"].strip() if isinstance(value.get("filter"), str) else "",
            settings=settings if kind == "esri" and isinstance(settings, dict) else {},
            visible=shown,
            pinned=pinned,
        )
    problems.append(f"layers[{index}] の type「{kind}」は cog・file・wms・wmts・wfs・esri・ogc-features・ogc-tiles・wcs・ogc-coverage・xyz のいずれかで指定")
    return None


def startup_layers_of(value: Any, problems: list[str]) -> list[StartupLayer]:
    if not isinstance(value, list):
        problems.append("layers は配列で指定")
        return []
    return [x for x in (startup_layer_of(v, problems, i) for i, v in enumerate(value)) if x is not None]


class StartupLayerKeys:
    #: `layers`: added to an empty project when QGIS starts (the first entry at the bottom).
    startup_layers: list[StartupLayer] = setting("layers", startup_layers_of, make=list)


def resolve_url(url: str, config_source: str) -> str:
    """
    A URL of the settings file as it is to be opened: relative ones (`./data/x.geojson`)
    against the settings file (a URL or a local path, as the viewer resolves them
    against its page); `//host/…` as https.
    """
    if url.startswith("//"):
        return "https:" + url
    if re.match(r"^https?://", url, re.IGNORECASE):
        return url
    if re.match(r"^https?://", config_source, re.IGNORECASE):
        return urljoin(config_source, url)
    if not config_source:
        return url
    base = posixpath.dirname(config_source.replace("\\", "/"))
    return posixpath.normpath(posixpath.join(base, unquote(url)))


@dataclass
class LayerSource:
    """What QGIS opens: the kind of layer (raster, vector, vectortile), its provider and source, and its name."""
    kind: str
    provider: str
    source: str
    name: str
    #: OGC API – Features: the condition, set as the layer's filter.
    subset: str = ""
    #: What QGIS cannot do of the entry (shown with the layer's name).
    notes: list[str] = field(default_factory=list)
    #: An Esri feature layer's own address (asked for why it does not open; "" for the others).
    url: str = ""


def _name_of(url: str) -> str:
    path = urlsplit(url).path if re.match(r"^https?://", url, re.IGNORECASE) else url
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    return unquote(parts[-1]) if parts else url


def _esri_name(url: str) -> str:
    """An Esri service's name: the part before FeatureServer / MapServer / ImageServer."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    for i, p in enumerate(parts):
        if p.lower() in ("featureserver", "mapserver", "imageserver") and i > 0:
            return unquote(parts[i - 1])
    return _name_of(url)


def esri_parts(url: str) -> Optional[tuple[str, str, str]]:
    """An Esri service URL's service (…/FeatureServer), its kind (featureserver, mapserver, imageserver) and the layer's number in it ("" when none)."""
    m = _ESRI.match(url.split("?", 1)[0].split("#", 1)[0])
    if not m:
        return None
    return m.group("service"), m.group("kind").lower(), m.group("id") or ""


def _esri_layer_in(url: str) -> str:
    """The layer an Esri URL names on its own: its number, a map service's whole map, an image service ("" when it does not)."""
    parts = esri_parts(url)
    if parts is None:
        return ""
    _service, kind, number = parts
    return number or {"mapserver": "map", "imageserver": "image"}.get(kind, "")


def esri_lookup(layer: StartupLayer, config_source: str) -> Optional[str]:
    """
    The service whose list says which layer an `esri` entry names (its
    `layer` a name, on a FeatureServer or MapServer URL without a number);
    None when it needs no looking up.
    """
    if layer.type != "esri" or _NUMBER.fullmatch(layer.layer):
        return None
    parts = esri_parts(resolve_url(layer.url, config_source))
    if parts is None:
        return None
    service, kind, number = parts
    if number or kind == "imageserver" or (kind == "mapserver" and layer.layer == "map"):
        return None
    return service


def esri_layer_id(service: Any, name: str) -> Optional[str]:
    """The number of the layer or table called `name` in a service's information (its name as written, else ignoring case)."""
    rows = [x for key in ("layers", "tables") for x in ((service or {}).get(key) or []) if isinstance(x, dict)
            and isinstance(x.get("id"), int) and isinstance(x.get("name"), str)] if isinstance(service, dict) else []
    wanted = name.strip().casefold()
    for same in (lambda x: x["name"] == name, lambda x: x["name"].strip().casefold() == wanted):
        for x in rows:
            if same(x):
                return str(x["id"])
    return None


def esri_names(service: Any) -> list[str]:
    """The names of a service's layers and tables (for saying which there are)."""
    if not isinstance(service, dict):
        return []
    return [x["name"] for key in ("layers", "tables") for x in service.get(key) or [] if isinstance(x, dict) and isinstance(x.get("name"), str)]


def esri_layer_problem(answer: Any) -> str:
    """
    Why an Esri URL is not a layer QGIS can open, from what it answers
    (`?f=json`): a service's information instead of a layer's ("" when it
    is a layer's).
    """
    if not isinstance(answer, dict):
        return "レイヤーの情報でない応答"
    if "fields" in answer or "geometryType" in answer or answer.get("type") in ("Feature Layer", "Table"):
        return ""
    if "layers" in answer or "tables" in answer:
        return "URL がサービス（レイヤー番号か名前を layer に）"
    return "レイヤーの情報でない応答"


_NUMBER = re.compile(r"\d+")


def _vsi(url: str) -> str:
    return "/vsicurl/" + url if re.match(r"^https?://", url, re.IGNORECASE) else url


def _ows_uri(params: dict[str, str]) -> str:
    """A WMS / WMTS / XYZ provider source (key=value pairs, the URL last as QGIS writes it)."""
    return "&".join(f"{k}={v}" for k, v in params.items())


def _service_base(url: str, kind: str) -> str:
    """An Esri service URL without the layer id, query or trailing slash."""
    u = url.split("?", 1)[0].rstrip("/")
    return re.sub(r"/\d+$", "", u) if kind != "feature" else u


def layer_source(layer: StartupLayer, config_source: str, authcfg: Optional[str] = None) -> LayerSource:
    """The QGIS layer for an entry of `layers` (its URL resolved against the settings file)."""
    url = resolve_url(layer.url, config_source)
    auth = {"authcfg": authcfg} if authcfg else {}
    notes: list[str] = []
    t = layer.type
    if t == "cog":
        return LayerSource("raster", "gdal", _vsi(url), _name_of(url))
    if t == "file":
        name = _name_of(url)
        lower = name.lower()
        if lower.endswith(".zip"):
            return LayerSource("vector", "ogr", "/vsizip/" + _vsi(url), name)
        if re.search(r"\.(tiff?|jpe?g|png|jp2|ntf|nitf|img|vrt)$", lower):
            return LayerSource("raster", "gdal", _vsi(url), name)
        return LayerSource("vector", "ogr", _vsi(url), name)
    if t == "xyz":
        template, _, fragment = url.partition("#")
        options = dict(p.split("=", 1) for p in fragment.split("&") if "=" in p)
        params = {"type": "xyz", **auth}
        if options.get("zmin"):
            params["zmin"] = options["zmin"]
        if options.get("zmax"):
            params["zmax"] = options["zmax"]
        params["url"] = quote(template, safe=":/?=,{}-")
        return LayerSource("raster", "wms", _ows_uri(params), unquote(options.get("name", "")) or _name_of(template.split("{", 1)[0]) or "XYZ")
    if t == "wms":
        params = {"crs": "EPSG:3857", "format": layer.format or "image/png", "layers": layer.layer, "styles": "", **auth, "url": url}
        return LayerSource("raster", "wms", _ows_uri(params), layer.layer)
    if t == "wmts":
        capabilities = url if "request=getcapabilities" in url.lower() else url + ("&" if "?" in url else "?") + "SERVICE=WMTS&REQUEST=GetCapabilities"
        params = {"contextualWMSLegend": "0", "crs": "EPSG:3857", "dpiMode": "7", "format": layer.format or "image/png",
                  "layers": layer.layer, "styles": "default", "tileMatrixSet": layer.matrix_set or "GoogleMapsCompatible", **auth,
                  "url": quote(capabilities, safe=":/?=&,")}
        if not layer.matrix_set:
            notes.append("matrixSet なし（GoogleMapsCompatible を使用）")
        return LayerSource("raster", "wms", _ows_uri(params), layer.layer, notes=notes)
    if t == "wfs":
        source = f"url='{url}' typename='{layer.layer}' version='auto'" + (f" authcfg='{authcfg}'" if authcfg else "")
        return LayerSource("vector", "WFS", source, layer.layer)
    if t == "ogc-features":
        source = f"url='{url.rstrip('/')}' typename='{layer.layer}'" + (f" authcfg='{authcfg}'" if authcfg else "")
        if layer.bbox:
            source += " restrictToRequestBBOX='1'"
            notes.append("bbox は表示範囲での読み込みに置き換え")
        return LayerSource("vector", "OAPIF", source, layer.layer, subset=layer.filter, notes=notes)
    if t == "ogc-tiles":
        base = url.rstrip("/")
        collection = "" if layer.layer == "*" else f"/collections/{layer.layer}"
        fmt = layer.format or "application/vnd.mapbox-vector-tile"
        template = f"{base}{collection}/tiles/WebMercatorQuad/{{z}}/{{y}}/{{x}}"
        if fmt == "application/vnd.mapbox-vector-tile":
            params = {"type": "xyz", "url": template + "?f=mvt", **auth}
            return LayerSource("vectortile", "", urlencode(params, safe=":/{}?="), layer.layer if layer.layer != "*" else _name_of(base))
        f = "jpg" if "jpeg" in fmt else "png"
        params = {"type": "xyz", **auth, "url": quote(f"{template}?f={f}", safe=":/?=,{}")}
        return LayerSource("raster", "wms", _ows_uri(params), layer.layer if layer.layer != "*" else _name_of(base))
    if t == "wcs":
        params = {"identifier": layer.layer, **auth, "url": url}
        if layer.bbox:
            notes.append("bbox は無視（全体を読み込み）")
        return LayerSource("raster", "wcs", urlencode(params, safe=":/"), layer.layer, notes=notes)
    if t == "ogc-coverage":
        return LayerSource("raster", "gdal", f"OGCAPI:{url.rstrip('/')}/collections/{layer.layer}", layer.layer)
    if t == "esri":
        parts = esri_parts(url)
        kind = parts[1] if parts else ("featureserver" if "/featureserver/" in url.lower() else "")
        number = layer.layer if _NUMBER.fullmatch(layer.layer) else (parts[2] if parts else "")
        if kind == "featureserver" or (kind == "mapserver" and layer.layer != "map" and number):
            # A layer's own number (or the one in the URL, the layer named by name): ArcGIS's feature layer.
            target = (f"{parts[0]}/{number}" if number else parts[0]) if parts else url
            source = f"crs='EPSG:4326' url='{target}'" + (f" authcfg='{authcfg}'" if authcfg else "")
            name = layer.layer if not _NUMBER.fullmatch(layer.layer) else f"{_esri_name(url)} {number}"
            return LayerSource("vector", "arcgisfeatureserver", source, name, url=target)
        if layer.settings:
            notes.append("表示ルール（settings）は QGIS の ArcGIS プロバイダーで未対応")
        base = _service_base(url, "service")
        source = f"crs='EPSG:3857' format='PNG32' layer='' url='{base}'" + (f" authcfg='{authcfg}'" if authcfg else "")
        return LayerSource("raster", "arcgismapserver", source, _esri_name(base), notes=notes)
    raise ValueError(t)
