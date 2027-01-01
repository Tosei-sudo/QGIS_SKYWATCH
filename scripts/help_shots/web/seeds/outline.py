"""「外形の入力」の写真のデータ: 駐機場の絵（0.4 m の画素）2 枚と、その旅客機の 1 点・2 点の観測記録。

    python3 outline.py <模擬サーバーのデータのフォルダ> <rest のアドレス>
"""
import math
import os
import sys

import numpy as np
from common import CATALOG, DAY, RECORDS, Server, ago
from osgeo import gdal, osr
from PIL import Image, ImageDraw, ImageFilter

gdal.UseExceptions()
SIZE, METRE = 2000, 0.4
LON, LAT = 139.7560, 35.3060
KIND = "航空機 > 旅客機"
#: 機体（中心の画素・向き・大きさの倍率）。倍率 1 で長さ 60 m・幅 56 m。どれも画像のまん中のあたりに並べる。
PLANES = [(520, 620, 242, 1.0), (800, 760, 242, 0.72), (1060, 900, 240, 1.06), (1330, 1050, 242, 0.78), (1560, 1190, 243, 0.95), (700, 1230, 62, 0.7), (1010, 1400, 62, 0.72)]


def body(k: float) -> list:
    """機体の形（前が +y、m）: 胴体・主翼・尾翼の多角形。"""
    r = 2.9
    nose = [(r * math.sin(t) * 1.0, 24 + 6 * math.cos(t)) for t in np.linspace(-math.pi / 2, math.pi / 2, 15)]
    hull = [*nose, (r, -16), (0.7, -30), (-0.7, -30), (-r, -16)]
    parts = [hull]
    for s in (1, -1):
        parts += [[(s * 2, 8), (s * 28, -9), (s * 28, -12.5), (s * 11, -6), (s * 2, -5)], [(s * 1, -21), (s * 10, -28), (s * 10, -30.5), (s * 1, -27)],
                  [(s * 9 - 1.7, 6), (s * 9 + 1.7, 6), (s * 9 + 1.5, -1), (s * 9 - 1.5, -1)]]
    return [[(x * k, y * k) for x, y in p] for p in parts]


def scene(seed: int, planes: list) -> np.ndarray:
    """駐機場（コンクリートの目地・誘導線・車両）と機体（影つき）。"""
    rnd, up = np.random.default_rng(seed), 2
    im = Image.new("RGB", (SIZE * up, SIZE * up), (168, 164, 152))
    d = ImageDraw.Draw(im)
    t = math.radians(62)
    along, across = (math.sin(t), -math.cos(t)), (math.cos(t), math.sin(t))

    def at(a: float, c: float) -> tuple:
        return ((SIZE / 2 + along[0] * a + across[0] * c) * up, (SIZE / 2 + along[1] * a + across[1] * c) * up)

    for i in range(-60, 60):
        d.line([at(i * 50, -2000), at(i * 50, 2000)], fill=(160, 156, 144), width=2)
        d.line([at(-2000, i * 50), at(2000, i * 50)], fill=(160, 156, 144), width=2)
    # 誘導路・草地・ターミナルの屋根（明るい所と暗い所の両方があると、表示の明るさが極端にならない）
    for top, bottom, colour in ((-2000, -900, (66, 78, 54)), (-900, -520, (104, 106, 108)), (700, 2000, (236, 236, 230))):
        d.polygon([at(-2000, top), at(2000, top), at(2000, bottom), at(-2000, bottom)], fill=colour)
    for x, y, h, k in PLANES:
        c, s = math.cos(math.radians(h)), math.sin(math.radians(h))
        d.line([((x - s * 260) * up, (y + c * 260) * up), ((x + s * 110 * k) * up, (y - c * 110 * k) * up)], fill=(206, 168, 62), width=5)
    for _ in range(46):
        a, c = rnd.uniform(-900, 900), rnd.uniform(-480, 620)
        w, v = rnd.uniform(5, 9), rnd.uniform(12, 26)
        d.polygon([at(a, c), at(a + v, c), at(a + v, c + w), at(a, c + w)], fill=tuple(int(q) for q in rnd.choice([(232, 232, 226), (196, 92, 60), (88, 104, 128), (226, 200, 96)])))
    shade = Image.new("L", im.size, 0)
    sd = ImageDraw.Draw(shade)
    shapes = []
    for x, y, h, k in planes:
        c, s = math.cos(math.radians(h)), math.sin(math.radians(h))
        shapes.append([[((x + (px * c + py * s) / METRE) * up, (y + (px * s - py * c) / METRE) * up) for px, py in p] for p in body(k)])
    for p in (p for shape in shapes for p in shape):
        sd.polygon([(u - 26, v - 20) for u, v in p], fill=130)
    im = Image.composite(Image.new("RGB", im.size, (38, 40, 48)), im, shade.filter(ImageFilter.GaussianBlur(3)))
    d = ImageDraw.Draw(im)
    for shape in shapes:
        for i, p in enumerate(shape):
            d.polygon(p, fill=(244, 245, 246) if i == 0 else (226, 229, 233) if len(p) != 4 or i % 3 else (150, 156, 164))
        d.polygon(shape[0], fill=(244, 245, 246))
    a = np.asarray(im.filter(ImageFilter.GaussianBlur(1.6)).resize((SIZE, SIZE), Image.LANCZOS)).astype(float)
    return np.clip(a + rnd.normal(0, 4.0, (SIZE, SIZE, 1)), 1, 255).astype("uint8")


K = METRE / 111_195


def place(x: float, y: float) -> tuple:
    return LON + (x - SIZE / 2) * K / math.cos(math.radians(LAT)), LAT - (y - SIZE / 2) * K


def write(path: str, rgb: np.ndarray) -> None:
    d = gdal.GetDriverByName("GTiff").Create(path, SIZE, SIZE, 3, gdal.GDT_Byte, ["TILED=YES", "COMPRESS=DEFLATE"])
    west, north = place(0, 0)
    d.SetGeoTransform((west, K / math.cos(math.radians(LAT)), 0, north, 0, -K))
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    d.SetProjection(wgs.ExportToWkt())
    for i in range(3):
        d.GetRasterBand(i + 1).WriteArray(rgb[:, :, i])


def main(data: str, rest: str) -> None:
    s = Server(data, rest)
    days = {"OPTX1_APRON_01": ago(9, "10:12"), "OPTX2_APRON_02": ago(2, "10:38")}
    ring = [list(place(x, y)) for x, y in ((0, SIZE), (0, 0), (SIZE, 0), (SIZE, SIZE), (0, SIZE))]
    wgs = {"wkid": 4326}
    images = []
    for n, (name, at) in enumerate(days.items()):
        path = os.path.join(data, "files", "catalog", f"{name}.tif")
        write(path, scene(n + 1, PLANES))
        images.append({"attributes": {"IMG_ID": name, "ACQ_TIME": at, "REG_TIME": at + DAY // 8, "SYS_TIME": at + DAY // 8, "SENSOR_NAME": f"OPT-X{n + 1}", "OFF_NADIR": 12.0,
                                      "SAT_AZIMUTH": 180, "CLOUD": 0.0, "STATUS": "PUBLISHED", "FILE_PATH": path}, "geometry": {"rings": [ring], "spatialReference": wgs}})
    s.ask(f"{CATALOG}/addFeatures", features=images)
    (first, before), (second, now) = days.items()

    def record(n: int, image: str, at: int, **more) -> dict:
        x, y, _h, _k = PLANES[n]
        lon, lat = place(x, y)
        return {"attributes": {"OBS_ID": f"shot-{image[-2:]}-{n}", "IMAGE_ID": image, "IMAGE_NAME": f"{image}.tif", "IMAGE_TIME": at, "SATELLITE": image[:3] + "-" + image[3:5],
                               "OBJECT_ID": f"shot-{n}", "OBJECT_NAME": f"旅客機 {n + 1:02d}", "KIND": KIND, "ACTIVITY": "駐機", "PRESENT": 1, "OBSERVER": "鈴木", "CREATED_AT": at,
                               "UPDATED_AT": at, "IMAGE_FILE": f"{image}.tif", "PIXEL_X": x, "PIXEL_Y": y, **more}, "geometry": {"x": lon, "y": lat, "spatialReference": wgs}}

    def size(n: int, wide: bool) -> dict:
        _x, _y, h, k = PLANES[n]
        return {"LENGTH_M": round(60 * k, 1), "HEADING": h, **({"WIDTH_M": round(56 * k, 1)} if wide else {})}

    s.ask(f"{RECORDS}/addFeatures", features=[*(record(n, second, now, **(size(n, False) if n in (3, 4) else {})) for n in range(len(PLANES))),
                                              *(record(n, first, before, **size(n, True)) for n in (2, 4))])


if __name__ == "__main__":
    main(*sys.argv[1:3])
