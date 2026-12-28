"""
見えている範囲だけを描く (qgis_io/layer_reach.py) on real map canvases, against a map service in WGS 84: a UTM map that QGIS
takes to cross the 180th meridian shows it, each place where it is, for a few requests; the layers left as they were.
"""
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererSequentialJob, QgsMapSettings, QgsPointXY, QgsProject,
    QgsRasterLayer, QgsRasterProjector, QgsRectangle,
)
from qgis.gui import QgsMapCanvas  # noqa: E402
from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QSize, QThreadPool  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.qgis_io import layer_reach  # noqa: E402
from mikage.qgis_io.calm_cancel import CalmProjector  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

WGS84 = "EPSG:4326"
SIZE = (900, 500)
BLANK = QColor(255, 0, 255)
WORLD = (-180.0, -90.0, 180.0, 90.0)


def colours(lon, lat):
    """The earth's colours: a place's own, the same at 180° and −180°."""
    a, b = np.radians(lon) * 3, np.radians(lat) * 6
    return [np.uint8(128 + 100 * f) for f in (np.sin(a), np.cos(a), np.sin(b))]


def picture(west, south, east, north, width, height, mercator=False) -> bytes:
    """A PNG of the earth's colours over a box (degrees, or metres of Web Mercator)."""
    x = west + (np.arange(width) + 0.5) * (east - west) / width
    y = north - (np.arange(height) + 0.5) * (north - south) / height
    if mercator:
        x, y = np.degrees(x / 6378137), np.degrees(np.arctan(np.sinh(y / 6378137)))
    lon, lat = np.meshgrid(x, y)
    out = np.empty((height, width, 4), np.uint8)
    out[..., 2], out[..., 1], out[..., 0] = colours(lon, lat)
    out[..., 3] = np.where((np.abs(lon) <= 180) & (np.abs(lat) <= 90), 255, 0)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    QImage(out.tobytes(), width, height, QImage.Format.Format_ARGB32).save(buffer, "PNG")
    return bytes(data)


#: What a WMS (1.1.1) and a WMTS say of themselves: one layer of the whole earth in WGS 84.
WMS = """<?xml version="1.0"?><WMT_MS_Capabilities version="1.1.1"><Service><Name>OGC:WMS</Name><Title>m</Title></Service>
<Capability><Request>{asks}</Request><Layer><Title>m</Title><SRS>EPSG:4326</SRS><Layer><Name>0</Name><Title>a</Title>
<LatLonBoundingBox minx="-180" miny="-90" maxx="180" maxy="90"/>
<BoundingBox SRS="EPSG:4326" minx="-180" miny="-90" maxx="180" maxy="90"/></Layer></Layer></Capability></WMT_MS_Capabilities>"""
WMS_ASK = """<{name}><Format>{kind}</Format><DCPType><HTTP><Get><OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink"
xlink:href="{url}/wms?"/></Get></HTTP></DCPType></{name}>"""
WMTS = """<?xml version="1.0"?><Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1"
version="1.0.0"><Contents><Layer><ows:Title>a</ows:Title><ows:Identifier>a</ows:Identifier><ows:WGS84BoundingBox>
<ows:LowerCorner>-180 -90</ows:LowerCorner><ows:UpperCorner>180 90</ows:UpperCorner></ows:WGS84BoundingBox>
<Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format><TileMatrixSetLink>
<TileMatrixSet>g</TileMatrixSet></TileMatrixSetLink><ResourceURL format="image/png" resourceType="tile"
template="{url}/tile/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png"/></Layer><TileMatrixSet><ows:Identifier>g</ows:Identifier>
<ows:SupportedCRS>urn:ogc:def:crs:EPSG::4326</ows:SupportedCRS>{matrices}</TileMatrixSet></Contents></Capabilities>"""
WMTS_MATRIX = """<TileMatrix><ows:Identifier>{z}</ows:Identifier><ScaleDenominator>{scale}</ScaleDenominator><TopLeftCorner>90 -180
</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight><MatrixWidth>{wide}</MatrixWidth><MatrixHeight>{high}</MatrixHeight>
</TileMatrix>"""


def capabilities(url: str, service: str) -> bytes:
    if service == "WMS":
        asks = "".join(WMS_ASK.format(name=name, kind=kind, url=url)
                       for name, kind in (("GetCapabilities", "application/vnd.ogc.wms_xml"), ("GetMap", "image/png")))
        return WMS.format(asks=asks).encode()
    metres = 0.703125 * math.pi * 6378137 / 180
    matrices = "".join(WMTS_MATRIX.format(z=z, scale=metres / 2 ** z / 0.00028, wide=2 * 2 ** z, high=2 ** z) for z in range(16))
    return WMTS.format(url=url, matrices=matrices).encode()


class Service(ThreadingHTTPServer):
    """ArcGIS's map services 「areas」 (drawn anew each time) and 「cached」 (tiles), a WMS and a WMTS, in WGS 84, and XYZ tiles."""
    daemon_threads = True

    def __init__(self):
        self.asked: list = []
        self.full = WORLD
        super().__init__(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server_address[1]}"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _say(self, body, kind="image/png"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        words = {k: v[0] for k, v in parse_qs(url.query).items()}
        asked = {k.lower(): v for k, v in words.items()}
        if asked.get("request") == "GetCapabilities":
            return self._say(capabilities(self.server.url, asked["service"]), "text/xml")
        if asked.get("request") == "GetMap":
            width, height = int(asked["width"]), int(asked["height"])
            self.server.asked.append((width, height))
            return self._say(picture(*(float(v) for v in asked["bbox"].split(",")), width, height))
        tile = re.search(r"/(tile|xyz)/(\d+)/(\d+)/(\d+)", url.path)
        if tile:
            self.server.asked.append((256, 256))
            z, a, b = (int(v) for v in tile.groups()[1:])
            if tile.group(1) == "tile":  # (row, column)
                step = 180 / 2 ** z
                return self._say(picture(-180 + b * step, 90 - (a + 1) * step, -180 + (b + 1) * step, 90 - a * step, 256, 256))
            half = math.pi * 6378137
            step = 2 * half / 2 ** z
            return self._say(picture(-half + a * step, half - (b + 1) * step, -half + (a + 1) * step, half - b * step, 256, 256, True))
        if url.path.endswith("/export"):
            width, height = (int(v) for v in words["size"].split(","))
            self.server.asked.append((width, height))
            return self._say(picture(*(float(v) for v in words["bbox"].split(",")), width, height))
        sr = {"wkid": 4326, "latestWkid": 4326}
        full = {**dict(zip(("xmin", "ymin", "xmax", "ymax"), self.server.full)), "spatialReference": sr}
        about = {"currentVersion": 11.3, "mapName": "m", "layers": [{"id": 0, "name": "a"}], "spatialReference": sr, "fullExtent": full,
                 "initialExtent": full, "units": "esriDecimalDegrees", "maxImageWidth": 4096, "maxImageHeight": 4096,
                 "supportedImageFormatTypes": "PNG32,PNG", "capabilities": "Map", "singleFusedMapCache": "/cached/" in url.path}
        if "/cached/" in url.path:
            about["tileInfo"] = {"rows": 256, "cols": 256, "dpi": 96, "origin": {"x": -180, "y": 90}, "spatialReference": sr, "lods": [
                {"level": i, "resolution": 0.703125 / 2 ** i, "scale": 295828763.795 / 2 ** i} for i in range(16)]}
        return self._say(json.dumps(about).encode(), "application/json")


@pytest.fixture(scope="module")
def server():
    made = Service()
    yield made
    made.shutdown()
    made.server_close()


@pytest.fixture
def service(server):
    server.asked.clear()
    server.full = WORLD
    yield server
    QgsProject.instance().removeAllMapLayers()


def layer_of(service, name) -> QgsRasterLayer:
    if name == "xyz":
        made = QgsRasterLayer(f"type=xyz&zmin=0&zmax=16&url={service.url}/xyz/{{z}}/{{x}}/{{y}}", name, "wms")
    elif name == "wms":
        made = QgsRasterLayer(f"crs=EPSG:4326&format=image/png&layers=0&styles=&url={service.url}/wms", name, "wms")
    elif name == "wmts":
        made = QgsRasterLayer("crs=EPSG:4326&dpiMode=7&format=image/png&layers=a&styles=default&tileMatrixSet=g"
                              f"&url={service.url}/wmts?SERVICE%3DWMTS%26REQUEST%3DGetCapabilities", name, "wms")
    else:
        made = QgsRasterLayer(f"crs='EPSG:3857' format='PNG32' layer='' url='{service.url}/{name}/MapServer'", name, "arcgismapserver")
    assert made.isValid(), made.error().summary()
    QgsProject.instance().addMapLayer(made)
    return made


def view(lon, lat, metres, zone, size=SIZE):
    """(the UTM zone's CRS, the box of `size` pixels of `metres` around a place)."""
    crs = QgsCoordinateReferenceSystem(f"EPSG:{32600 + zone}")
    middle = QgsCoordinateTransform(QgsCoordinateReferenceSystem(WGS84), crs, QgsProject.instance()).transform(QgsPointXY(lon, lat))
    return crs, QgsRectangle.fromCenterAndSize(middle, size[0] * metres, size[1] * metres)


def off(image, settings) -> tuple[float, float]:
    """(the share of the map left blank, the largest difference from the colours of the places shown)."""
    back = QgsCoordinateTransform(settings.destinationCrs(), QgsCoordinateReferenceSystem(WGS84), QgsProject.instance())
    blank, worst, n = 0, 0, 0
    for x in range(10, image.width() - 10, 37):
        for y in range(10, image.height() - 10, 31):
            place = back.transform(settings.mapToPixel().toMapCoordinates(x, y))
            colour = image.pixelColor(x, y)
            n += 1
            if colour == BLANK:
                blank += 1
                continue
            right = colours(place.x(), place.y())
            worst = max(worst, *(abs(int(a) - int(b)) for a, b in zip(right, (colour.red(), colour.green(), colour.blue()))))
    return blank / n, worst


@pytest.fixture
def maps():
    """Canvases as QGIS has its own, their layers drawn over what they show; closed after the test."""
    reach = layer_reach.LayerReach()
    made = []

    def make(layers, crs, box, rotation=0.0, watch=True) -> QgsMapCanvas:
        canvas = QgsMapCanvas()
        canvas.setCanvasColor(BLANK)
        canvas.resize(*SIZE)
        canvas.show()
        canvas.setPreviewJobsEnabled(False)
        if watch:
            reach.watch([canvas])
        canvas.setDestinationCrs(crs)
        canvas.setLayers(layers)
        canvas.setRotation(rotation)
        canvas.setExtent(box)
        made.append(canvas)
        return canvas

    make.reach = reach
    yield make
    for canvas in made:
        # (Not called off: QGIS can lose the thread of an ArcGIS layer's drawing called off, qgis_io/draw_threads.py.)
        wait_for(lambda canvas=canvas: not canvas.isDrawing(), 5000)
        canvas.setLayers([])
        canvas.close()
        canvas.deleteLater()
    reach.stop()
    APP.processEvents()


def shown(canvas, ms=20000) -> tuple[float, float]:
    """What the canvas shows once it is drawn (off)."""
    done, seen = [], []

    def ready() -> bool:
        # (Taken at once: QGIS may draw the map a second time by itself.)
        if done and not canvas.isDrawing() and not seen:
            seen.append(canvas.grab().toImage())
        return bool(seen)

    canvas.mapCanvasRefreshed.connect(lambda: done.append(True))
    canvas.refresh()
    assert wait_for(ready, ms), "still being drawn"
    return off(seen[0], canvas.mapSettings())


#: Views QGIS takes to cross the 180th meridian: around Japan far out, across the meridian, away from the zone's own part.
VIEWS = {
    "japan": (139.7, 35.6, 8000, 54, 0.0),
    "japan turned": (139.7, 35.6, 6000, 54, 33.0),
    "across": (179.9, 58.0, 500, 60, 0.0),
    "near it": (168.0, 60.0, 2500, 57, 0.0),
    "away": (-150.0, 40.0, 40, 54, 20.0),
}


@pytest.mark.parametrize("name", ["areas", "cached", "xyz", "wms", "wmts"])
@pytest.mark.parametrize("where", list(VIEWS))
def test_a_layer_is_drawn_where_the_map_shows_it(service, maps, name, where):
    lon, lat, metres, zone, turned = VIEWS[where]
    layer = layer_of(service, name)
    crs, box = view(lon, lat, metres, zone)
    settings = QgsMapSettings()
    settings.setDestinationCrs(crs)
    settings.setOutputSize(QSize(*SIZE))
    settings.setRotation(turned)
    settings.setExtent(box)
    assert layer_reach.times(settings, layer) > layer_reach.TOO_MUCH
    reach = layer.extent()
    told = []
    layer.crsChanged.connect(lambda: told.append("crs"))
    canvas = maps([layer], crs, box, turned)
    service.asked.clear()
    blank, worst = shown(canvas)
    assert blank <= 0.01 and worst < 30
    assert sum(w * h for w, h in service.asked) < 40 * SIZE[0] * SIZE[1]
    assert layer.crs().authid() == ("EPSG:3857" if name == "xyz" else WGS84)
    assert type(layer.pipe().projector()) is QgsRasterProjector and not told
    assert layer.extent() == reach and layer.wgs84Extent() == layer.wgs84Extent(True)


def test_a_layer_drawn_by_qgis_over_about_the_view_is_left_to_it(service):
    layer = layer_of(service, "areas")
    for lon, lat, metres, zone in ((139.7, 35.6, 1, 54), (139.7, 35.6, 1000, 54), (131.0, 33.0, 30, 52), (18.0, 65.0, 100, 33)):
        crs, box = view(lon, lat, metres, zone)
        settings = QgsMapSettings()
        settings.setLayers([layer])
        settings.setDestinationCrs(crs)
        settings.setOutputSize(QSize(*SIZE))
        settings.setExtent(box)
        assert 0.9 < layer_reach.times(settings, layer) <= layer_reach.TOO_MUCH
        changed = layer_reach.prepare(settings)
        assert layer.crs().authid() == WGS84 and type(layer.pipe().projector()) is CalmProjector
        layer_reach.put_back(changed)
        assert type(layer.pipe().projector()) is QgsRasterProjector


def test_a_layer_read_from_a_project_is_drawn_too(service, maps, tmp_path):
    """One QGIS made itself (a project opened), not Python."""
    layer_of(service, "areas")
    project = QgsProject.instance()
    path = str(tmp_path / "a.qgz")
    assert project.write(path)
    project.clear()
    assert project.read(path)
    layer = list(project.mapLayers().values())[0]
    canvas = maps([layer], *view(139.7, 35.6, 8000, 54))
    blank, worst = shown(canvas)
    assert blank <= 0.01 and worst < 30
    assert layer.crs().authid() == WGS84
    project.clear()


def test_a_service_of_one_country_is_drawn_across_the_meridian_view(service, maps):
    service.full = (120.0, 20.0, 150.0, 50.0)
    layer = layer_of(service, "areas")
    canvas = maps([layer], *view(139.7, 35.6, 8000, 54))
    _blank, worst = shown(canvas)
    assert worst < 30
    middle = canvas.grab().toImage().pixelColor(SIZE[0] // 2, SIZE[1] // 2)
    assert all(abs(int(a) - b) < 30 for a, b in zip(colours(139.7, 35.6), (middle.red(), middle.green(), middle.blue())))


def test_the_layers_are_as_they_were_when_no_drawing_starts(service, maps):
    layer = layer_of(service, "areas")
    crs, box = view(139.7, 35.6, 8000, 54)
    canvas = maps([layer], crs, box)
    shown(canvas)
    reach = maps.reach.canvases[0][0]
    settings = canvas.mapSettings()
    changed = layer_reach.prepare(settings)
    assert [(a, b.authid(), c) for a, b, c in changed] == [(layer, WGS84, QgsRectangle(*WORLD))] and layer.crs() == crs
    reach._changed = changed
    reach._over()
    assert layer.crs().authid() == WGS84 and type(layer.pipe().projector()) is QgsRasterProjector


def test_a_drawing_called_off_again_and_again_ends(service, maps):
    layers = [layer_of(service, "xyz"), layer_of(service, "cached")]
    crs, box = view(139.7, 35.6, 8000, 54)
    canvas = maps(layers, crs, box)
    for i in range(12):
        canvas.setExtent(view(139.7 - i, 35.6, 8000 + 100 * i, 54)[1])
        canvas.refresh()
        wait_for(lambda: False, 20 + 15 * (i % 4))
    blank, worst = shown(canvas)
    assert blank <= 0.01 and worst < 30
    assert [layer.crs().authid() for layer in layers] == ["EPSG:3857", WGS84]


def test_no_thread_is_lost_by_drawings_called_off(service, maps):
    """Called off just as they ask (qgis_io/calm_cancel.py): QGIS alone lost one of its threads in 5 to 50 such drawings."""
    pool = QThreadPool.globalInstance()
    assert pool.waitForDone(20000)
    most = pool.maxThreadCount()
    pool.setMaxThreadCount(max(most, 8))
    try:
        for metres in (100, 8000):  # (as QGIS draws them; over the view alone)
            canvas = maps([layer_of(service, "areas") for _ in range(3)], *view(139.7, 35.6, metres, 54))
            canvas.setParallelRenderingEnabled(True)
            for i in range(40):
                began = []
                canvas.renderStarting.connect(lambda: began.append(1))
                canvas.setExtent(view(139.7 - i / 1000, 35.6, metres, 54)[1])
                canvas.refresh()
                assert wait_for(lambda: began)
                time.sleep(0.0005 * (i % 20))
                canvas.stopRendering()
            blank, worst = shown(canvas)
            assert blank <= 0.01 and worst < 30
        assert pool.waitForDone(20000)
    finally:
        pool.setMaxThreadCount(most)


def test_once_stopped_the_canvas_is_qgis_s_own(service, maps):
    layer = layer_of(service, "areas")
    canvas = maps([layer], *view(139.7, 35.6, 1000, 54))
    maps.reach.watch([canvas])
    assert len(maps.reach.canvases) == 1  # (watched once)
    reach = maps.reach.canvases[0][0]
    assert reach.timers
    maps.reach.stop()
    assert not maps.reach.canvases and not reach.timers and reach.canvas is None
    blank, _worst = shown(canvas)
    assert blank <= 0.01


def test_a_drawing_beside_the_canvas_s(service):
    """周囲の先描き's own drawings (surround.py)."""
    layer = layer_of(service, "areas")
    crs, box = view(139.7, 35.6, 8000, 54)
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(crs)
    settings.setOutputSize(QSize(*SIZE))
    settings.setBackgroundColor(BLANK)
    settings.setExtent(box)
    job = QgsMapRendererSequentialJob(settings)
    with layer_reach.shown_only(settings):
        job.start()
    assert layer.crs().authid() == WGS84
    assert wait_for(lambda: not job.isActive(), 20000)
    blank, worst = off(job.renderedImage(), settings)
    assert blank <= 0.01 and worst < 30
