"""衛星画像に見える船の絵（コンテナ船・ばら積み船・自動車運搬船。すべて作り物）を、GeoTIFF 3 枚に描く。NumPy・Pillow・GDAL が要る。"""
import math
import os
import random
from datetime import datetime, timedelta, timezone

import numpy as np
from osgeo import gdal, osr
from PIL import Image, ImageDraw, ImageFilter

gdal.UseExceptions()
#: 1 画素の長さ（m）と、画像の大きさ
M, W, H = 0.8, 3200, 1700
KM = 111_320
#: 何日前・何時（UTC）の画像に、どの船が写るか
PLAN = [("OPTX1", 3, "box bulk car box bulk box car bulk"), ("OPTX2", 5, "car box bulk box box car bulk box"), ("OPTX1", 9, "bulk box car bulk box box car bulk")]


def ship(kind, length, width, seed):
    """北向きの船 1 隻（透明の上に、4 倍で描く）。"""
    r, scale = random.Random(seed), 4 / M
    w, h = int(width * scale), int(length * scale)
    im = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def box(left, top, right, bottom, fill, **more):
        d.rectangle([20 + w * left, 20 + h * top, 20 + w * right, 20 + h * bottom], fill=fill, **more)

    def line(x0, y0, x1, y1, fill, width):
        d.line([(20 + w * x0, 20 + h * y0), (20 + w * x1, 20 + h * y1)], fill=fill, width=width)

    def bridge(top, tall):
        box(.06, top, .94, top + tall, (226, 228, 226))
        box(.06, top + tall * .72, .94, top + tall, (150, 156, 160))

    hull = {"box": (52, 74, 104), "bulk": (122, 58, 44), "car": (196, 200, 200)}[kind]
    d.polygon([(20 + w * x, 20 + h * y) for x, y in ((.5, 0), (.86, .05), (1, .13), (1, .97), (.9, 1), (.1, 1), (0, .97), (0, .13), (.14, .05))], fill=hull)
    if kind == "box":
        bays = max(9, int(length / 15))
        for i in range(bays):
            top, tall = .12 + .83 * i / bays, .83 / bays * .84
            if i == int(bays * .72):
                bridge(top, tall)
                continue
            for j in range(9):
                c = r.choice([(176, 70, 52), (60, 104, 158), (214, 208, 190), (74, 128, 96), (206, 148, 58), (120, 124, 132)])
                box(.05 + j * .1, top, .142 + j * .1, top + tall, c)
    elif kind == "bulk":
        bridge(.86, .08)
        n = 5 if length < 190 else 7
        for i in range(n):
            top, bottom = .13 + .71 * i / n, .13 + .71 * i / n + .71 / n * .72
            box(.2, top, .8, bottom, (168, 108, 86), outline=(92, 44, 34), width=6)
            line(.5, top, .5, bottom, (110, 58, 46), 5)
        for i in range(1, n, 2):
            line(.5, .115 + .71 * i / n, .84, .05 + .71 * i / n, (222, 200, 90), 12)
    else:
        box(.05, .1, .95, .97, (222, 225, 224))
        box(.08, .11, .92, .16, (120, 130, 138))
        for i in range(14):
            left = .18 if i % 2 else .7
            box(left, .2 + i * .053, left + .12, .212 + i * .053, (150, 158, 162))
        line(.5, .18, .5, .95, (188, 194, 194), 5)
    return im


def noise(rng, small, big):
    return np.asarray(Image.fromarray((rng.random(small) * 255).astype("uint8")).resize(big, Image.BICUBIC), float) / 255 - .5


def sea(n):
    rng, tone = np.random.default_rng(n), [(24, 52, 60), (30, 58, 72), (22, 60, 62)][n]
    slow, wave = noise(rng, (18, 32), (W, H)), noise(rng, (H // 3, W // 9), (W, H))
    out = np.stack([c + slow * 9 + wave * 9 + rng.normal(0, 2.2, (H, W)) for c in tone], -1).clip(0, 255).astype("uint8")
    # 岸壁の明るい帯と、画像の外の黒い帯（ないと、2〜98 % の画像補正で船が白く飛び、海が黒くつぶれる）
    out[-110:] = (rng.normal(0, 7, (110, W, 1)) + np.array([226, 224, 216])).clip(0, 255).astype("uint8")
    out[:70] = (3, 5, 6)
    return Image.fromarray(out).convert("RGBA")


def draw(folder):
    """画像を folder に書き、[{id, at（ミリ秒）, path, box（西南東北）, ships: [{kind, length, width, lon, lat}]}] を返す。"""
    rnd, images = random.Random(11), []
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    for n, (sensor, days, kinds) in enumerate(PLAN):
        t = (datetime.now(timezone.utc) - timedelta(days=days)).replace(hour=1, minute=31 + n, second=0, microsecond=0)
        west, north = 139.70 + n * .03, 35.30 + n * .015
        k = KM * math.cos(math.radians(north))
        im, ships = sea(n), []
        for i, kind in enumerate(kinds.split()):
            length = {"box": rnd.randint(205, 330), "bulk": rnd.randint(160, 228), "car": rnd.randint(172, 200)}[kind]
            width = {"box": length / 7.4, "bulk": length / 6.4, "car": 32}[kind]
            px, py = 420 + (i % 4) * 790 + rnd.randint(-40, 40), 430 + (i // 4) * 840 + rnd.randint(-40, 40)
            heading = rnd.choice([18, 62, 118, 150, 205, 248, 300, 338]) + rnd.randint(-9, 9)
            s = ship(kind, length, width, n * 100 + i).rotate(-heading, expand=True, resample=Image.BICUBIC)
            s = s.resize((s.width // 4, s.height // 4), Image.LANCZOS)
            shadow = Image.new("RGBA", s.size, (4, 12, 16, 0))
            shadow.putalpha(s.getchannel("A").point(lambda v: int(v * .55)))
            im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(2)), (px - s.width // 2 + 5, py - s.height // 2 + 6))
            im.alpha_composite(s, (px - s.width // 2, py - s.height // 2))
            ships.append({"kind": kind, "length": length, "width": round(width), "lon": west + px * M / k, "lat": north - py * M / KM})
        name = f"{sensor}_{t:%Y%m%d_%H%M}"
        path = os.path.abspath(os.path.join(folder, name + ".tif"))
        pixels = np.asarray(im.convert("RGB").filter(ImageFilter.GaussianBlur(.6)))
        tif = gdal.GetDriverByName("GTiff").Create(path, W, H, 3, gdal.GDT_Byte, ["COMPRESS=DEFLATE", "TILED=YES", "PHOTOMETRIC=RGB"])
        tif.SetGeoTransform((west, M / k, 0, north, 0, -M / KM))
        tif.SetProjection(wgs84.ExportToWkt())
        for b in range(3):
            tif.GetRasterBand(b + 1).WriteArray(pixels[:, :, b])
        tif = None
        images.append({"id": name, "at": int(t.timestamp() * 1000), "path": path, "box": (west, north - H * M / KM, west + W * M / k, north), "ships": ships})
    return images
