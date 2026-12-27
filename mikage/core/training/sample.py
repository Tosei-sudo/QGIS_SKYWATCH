"""
The sample services of mock_esri.py: their layers (as the plugin's settings
expect by default), sample features (dates near today), small GeoTIFFs for
the catalog, and the settings file that points the plugin at the mock.

Everything is made here without GDAL or NumPy, so it runs on any Python 3.9+.
"""
from __future__ import annotations

import getpass
import json
import math
import os
import random
import struct
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

DAY = 86_400_000
HOUR = 3_600_000

#: The sea area of the sample images (Tokyo Bay, near Yokosuka): west, south, east, north.
AREA = (139.72, 35.27, 139.78, 35.33)
PIXELS = 512

#: The sample satellites: name, NORAD-like number, series, kind, look side, max off-nadir, swath (km), RAAN offset.
SATELLITES = [
    ("OPT-X1", 99001, "OPT-X", "光学", "both", 30, 12, 0.0),
    ("OPT-X2", 99002, "OPT-X", "光学", "both", 30, 12, 90.0),
    ("SAR-Y1", 99011, "SAR-Y", "SAR", "right", 35, 30, 45.0),
    ("SAR-Y2", 99012, "SAR-Y", "SAR", "right", 35, 30, 225.0),
]

SATELLITE_IDS = {row[0]: f"SAT-{k + 1:06d}" for k, row in enumerate(SATELLITES)}

#: Other names of the sample satellites (satellite, alias as written in the table: one, or several with commas).
SATELLITE_ALIASES = [("OPT-X1", "OX1, OPTX-01"), ("OPT-X2", "OX2"), ("SAR-Y1", "SY1")]

#: The sample ground stations: id, name, lon, lat, lowest elevation (made up, as the minutes below).
GROUND_STATIONS = [("GS-000001", "房総局", 140.3, 35.15, 5), ("GS-000002", "北海道局", 143.2, 42.6, 5), ("GS-000003", "北欧局", 15.4, 78.2, 5)]
#: Who can use them: station, satellite (else None), system (else None), the minutes of a reception. OPT-X2 has rows of its own.
STATION_LINKS = [("GS-000001", None, "MOCK-OPT", 5), ("GS-000002", None, "MOCK-OPT", 5), ("GS-000002", None, "MOCK-SAR", 6),
                 ("GS-000003", "SAT-000002", None, 5)]
#: The steps after the reception: name, order, kind (None: all), usual and longer minutes, working hours (None: any time).
PROCESS_STEPS = [("画像化処理", 1, "光学", 20, 45, None, None), ("画像化処理", 1, "SAR", 50, 110, None, None),
                 ("システム間転送", 2, None, 15, 30, None, None), ("検疫", 3, None, 40, 90, "08:00", "20:00")]

#: The sample satellites' elements are for this time (UTC, ms after midnight) of the day before the data is made (the
#: day of the PC's calendar), their nodes turned with the Earth from those at TLE_REFERENCE (UTC ms): the passes over the
#: sample area on the next days (JST, as the plan's days) come at the same hours whenever and wherever the data is made.
#: (Elements of the very moment the data was made, before 2026-11-23, moved the passes with the hour: made before about
#: 11:30 JST, tomorrow had no shot to plan and the plan course stopped at 3-2.)
TLE_TIME_OF_DAY = int(2.5 * HOUR)
TLE_REFERENCE = 1_795_314_600_000  # 2026-11-22 02:30 UTC


# --- TLEs -------------------------------------------------------------------------------------------------


def sidereal_degrees(ms: int) -> float:
    """Greenwich mean sidereal time at `ms` (UTC), in degrees."""
    return (280.46061837 + 360.98564736629 * (ms / DAY + 2440587.5 - 2451545.0)) % 360


def tle_epoch(now: int) -> tuple[int, float]:
    """The sample TLEs' epoch for data made at `now`, and how far their nodes turn from the reference (degrees)."""
    today = datetime.fromtimestamp(now / 1000).date()
    epoch = int(datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() * 1000) - DAY + TLE_TIME_OF_DAY
    return epoch, sidereal_degrees(epoch) - sidereal_degrees(TLE_REFERENCE)


def _checksum(line: str) -> str:
    return str(sum(int(c) if c.isdigit() else 1 if c == "-" else 0 for c in line) % 10)


def tle(number: int, epoch_ms: int, inclination: float, raan: float, mean_anomaly: float, mean_motion: float) -> tuple[str, str]:
    """A two-line element set (near-circular orbit) with valid checksums."""
    d = datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc)
    start = datetime(d.year, 1, 1, tzinfo=timezone.utc)
    day = 1 + (d - start).total_seconds() / 86400
    line1 = f"1 {number:05d}U 26900A   {d.year % 100:02d}{day:012.8f}  .00000100  00000-0  40000-4 0  999"
    line2 = (f"2 {number:05d} {inclination:8.4f} {raan % 360:8.4f} 0001300  90.0000 {mean_anomaly % 360:8.4f} "
             f"{mean_motion:11.8f}{1:5d}")
    return line1 + _checksum(line1), line2 + _checksum(line2)


# --- GeoTIFF ----------------------------------------------------------------------------------------------


def write_geotiff(path: str, width: int, height: int, rgb: bytes, west: float, north: float, dx: float, dy: float) -> None:
    """An uncompressed RGB GeoTIFF in WGS 84 (EPSG:4326)."""
    rows_per_strip = 16
    strips = [(y, min(rows_per_strip, height - y)) for y in range(0, height, rows_per_strip)]
    row_bytes = width * 3
    header = 8
    tags: list[tuple[int, int, int, bytes]] = []  # tag, type, count, value bytes

    def add(tag: int, kind: int, values: list, fmt: str) -> None:
        tags.append((tag, kind, len(values), struct.pack("<" + fmt * len(values), *values)))

    data_offset = None  # filled below
    add(256, 4, [width], "I")
    add(257, 4, [height], "I")
    add(258, 3, [8, 8, 8], "H")
    add(259, 3, [1], "H")
    add(262, 3, [2], "H")
    add(273, 4, [0] * len(strips), "I")  # placeholder
    add(277, 3, [3], "H")
    add(278, 4, [rows_per_strip], "I")
    add(279, 4, [n * row_bytes for _, n in strips], "I")
    add(284, 3, [1], "H")
    add(339, 3, [1, 1, 1], "H")
    add(33550, 12, [dx, dy, 0.0], "d")
    add(33922, 12, [0.0, 0.0, 0.0, west, north, 0.0], "d")
    add(34735, 3, [1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 1, 2048, 0, 1, 4326], "H")
    tags.sort()
    ifd_size = 2 + len(tags) * 12 + 4
    extra_at = header + ifd_size
    extra = b""
    entries = []
    for tag, kind, count, value in tags:
        if len(value) <= 4:
            entries.append((tag, kind, count, value.ljust(4, b"\0"), None))
        else:
            if len(extra) % 2:
                extra += b"\0"
            entries.append((tag, kind, count, None, extra_at + len(extra)))
            extra += value
    data_offset = extra_at + len(extra)
    offsets = [data_offset + y * row_bytes for y, _ in strips]
    # Put the real strip offsets in place.
    packed_offsets = struct.pack("<" + "I" * len(offsets), *offsets)
    out_extra = bytearray(extra)
    ifd = bytearray(struct.pack("<H", len(entries)))
    for tag, kind, count, value, at in entries:
        if tag == 273:
            if at is None:
                value = packed_offsets.ljust(4, b"\0")
            else:
                out_extra[at - extra_at:at - extra_at + len(packed_offsets)] = packed_offsets
        ifd += struct.pack("<HHI", tag, kind, count) + (value if at is None else struct.pack("<I", at))
    ifd += struct.pack("<I", 0)
    with open(path, "wb") as f:
        f.write(b"II*\0" + struct.pack("<I", header))
        f.write(bytes(ifd))
        f.write(bytes(out_extra))
        f.write(rgb)


def _inside(px: float, py: float, ship: dict, scale: float) -> bool:
    """Whether a pixel is on a ship (a rotated rectangle, in pixels)."""
    a = math.radians(ship["heading"])
    dx, dy = px - ship["px"], py - ship["py"]
    along = dx * math.sin(a) - dy * math.cos(a)
    across = dx * math.cos(a) + dy * math.sin(a)
    return abs(along) <= ship["length"] / scale / 2 and abs(across) <= ship["width"] / scale / 2


def render(seed: int, ships: list[dict], sar: bool, west: float, north: float, dx: float, dy: float) -> bytes:
    """A sea with a coast to the west and ships on it."""
    rnd = random.Random(seed)
    metres = dx * 111_320 * math.cos(math.radians(north))
    out = bytearray(PIXELS * PIXELS * 3)
    for ship in ships:
        ship["px"] = (ship["lon"] - west) / dx
        ship["py"] = (north - ship["lat"]) / dy
    for y in range(PIXELS):
        coast = 60 + 18 * math.sin(y / 90 + seed) + 6 * math.sin(y / 17)
        for x in range(PIXELS):
            n = rnd.randint(-6, 6)
            if x < coast:
                v = (110 + n, 120 + n, 80 + n) if not sar else (95 + n * 3, 95 + n * 3, 95 + n * 3)
            else:
                v = (20 + n, 45 + n, 70 + n) if not sar else (15 + n, 15 + n, 15 + n)
            i = (y * PIXELS + x) * 3
            out[i], out[i + 1], out[i + 2] = (max(0, min(255, c)) for c in v)
    for ship in ships:
        r = int(ship["length"] / metres) + 2
        for y in range(max(0, int(ship["py"]) - r), min(PIXELS, int(ship["py"]) + r + 1)):
            for x in range(max(0, int(ship["px"]) - r), min(PIXELS, int(ship["px"]) + r + 1)):
                if _inside(x + 0.5, y + 0.5, ship, metres):
                    i = (y * PIXELS + x) * 3
                    out[i], out[i + 1], out[i + 2] = (235, 235, 230) if not sar else (250, 250, 250)
    return bytes(out)


def ship_ring(ship: dict) -> list[list[float]]:
    """The outline of a ship (lon / lat), closed."""
    a = math.radians(ship["heading"])
    k = 111_320 * math.cos(math.radians(ship["lat"]))
    pts = []
    for s_along, s_across in ((1, 1), (1, -1), (-1, -1), (-1, 1), (1, 1)):
        along, across = s_along * ship["length"] / 2, s_across * ship["width"] / 2
        east = along * math.sin(a) + across * math.cos(a)
        north = along * math.cos(a) - across * math.sin(a)
        pts.append([round(ship["lon"] + east / k, 7), round(ship["lat"] + north / 111_320, 7)])
    return pts


# --- the images -------------------------------------------------------------------------------------------

#: The ships, moving a little between images (lon, lat, heading, length, width).
SHIPS = [
    (139.742, 35.312, 30, 180, 28),
    (139.752, 35.292, 120, 120, 20),
    (139.763, 35.318, 75, 90, 16),
    (139.770, 35.284, 160, 60, 12),
]


def _day_start(ms: int) -> int:
    return ms // DAY * DAY


def image_plans(now: Optional[int] = None) -> list[dict]:
    """The sample images: ids, times, satellites, extents and ships (made the same every time for one day)."""
    now = now if now is not None else int(time.time() * 1000)
    today = _day_start(now)
    plans = []
    for k, (sat, days, hour, sar) in enumerate([("OPT-X1", 6, 1.5, False), ("SAR-Y1", 5, 20.8, True), ("OPT-X2", 4, 1.7, False),
                                                ("OPT-X1", 2, 1.5, False), ("SAR-Y2", 1, 9.3, True), ("OPT-X2", 0, 1.6, False)]):
        acquired = today - days * DAY + int(hour * HOUR)
        if acquired > now - HOUR:
            acquired -= DAY
        plans.append(_image_plan(k, sat, acquired, sar))
    return plans


def _image_plan(k: int, sat: str, acquired: int, sar: bool) -> dict:
    rnd = random.Random(k)
    shift = (rnd.uniform(-0.003, 0.003), rnd.uniform(-0.003, 0.003))
    west, south, east, north = AREA[0] + shift[0], AREA[1] + shift[1], AREA[2] + shift[0], AREA[3] + shift[1]
    stamp = datetime.fromtimestamp(acquired / 1000, tz=timezone.utc).strftime("%Y%m%d_%H%M")
    ships = []
    for j, (lon, lat, heading, length, width) in enumerate(SHIPS):
        if (k + j) % 5 == 4:
            continue  # this ship has left
        drift = rnd.uniform(-0.0003, 0.0003)
        ships.append({"n": j, "lon": lon + drift, "lat": lat + drift / 2, "heading": heading + rnd.uniform(-5, 5), "length": length, "width": width})
    return {"id": f"{sat.replace('-', '')}_{stamp}", "satellite": sat, "acquired": acquired, "sar": sar, "box": (west, south, east, north),
            "ships": ships, "seed": k, "angle": round(rnd.uniform(5, 28), 1), "azimuth": round(rnd.uniform(0, 360), 1), "cloud": 0 if sar else round(rnd.uniform(0, 0.3), 2)}


def write_image(files: str, plan: dict) -> str:
    """The plan's GeoTIFF under files/catalog (made once); its path."""
    folder = os.path.join(files, "catalog")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, plan["id"] + ".tif")
    if not os.path.exists(path):
        west, south, east, north = plan["box"]
        dx, dy = (east - west) / PIXELS, (north - south) / PIXELS
        write_geotiff(path, PIXELS, PIXELS, render(plan["seed"], [dict(s) for s in plan["ships"]], plan["sar"], west, north, dx, dy), west, north, dx, dy)
    return path


def write_images(files: str) -> None:
    for plan in _created_plans(files):
        write_image(files, plan)


def _created_plans(files: str) -> list[dict]:
    path = os.path.join(files, "catalog", "images.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return []


def _keep_plans(files: str, plans: list[dict]) -> None:
    os.makedirs(os.path.join(files, "catalog"), exist_ok=True)
    with open(os.path.join(files, "catalog", "images.json"), "w", encoding="utf-8") as f:
        json.dump(plans, f, ensure_ascii=False, indent=1)


def _box_ring(box) -> list[list[float]]:
    w, s, e, n = box
    return [[w, s], [w, n], [e, n], [e, s], [w, s]]


def note_of(plan: dict) -> str:
    """The image's 備考 (for 「フリーワード」): a routine shot, or an urgent one with its request number in full-width letters."""
    return "横須賀港 定期観測" if plan.get("seed", 0) % 2 == 0 else "横須賀港 臨時観測（ＥＶ０１）"


def catalog_feature(plan: dict, files: str, base: str) -> dict:
    path = os.path.join(files, "catalog", plan["id"] + ".tif")
    return {"attributes": {
        "IMG_ID": plan["id"], "ACQ_TIME": plan["acquired"], "REG_TIME": plan.get("registered", plan["acquired"] + 3 * HOUR),
        "SYS_TIME": plan.get("registered", plan["acquired"] + 3 * HOUR), "SENSOR_NAME": plan["satellite"], "OFF_NADIR": plan["angle"],
        "SAT_AZIMUTH": plan["azimuth"], "CLOUD": plan["cloud"], "STATUS": "PUBLISHED", "NOTE": note_of(plan),
        "FILE_PATH": path, "COG_URL": f"{base}/files/catalog/{plan['id']}.tif",
    }, "geometry": {"rings": [_box_ring(plan["box"])]}}


def ai_features(plan: dict) -> list[dict]:
    """What the "external AI" found in an image: its ships, and one false alarm on land."""
    rnd = random.Random(plan["seed"] + 100)
    out = []
    for ship in plan["ships"]:
        out.append({"attributes": {"DET_ID": f"{plan['id']}-{ship['n']}", "IMAGE_ID": plan["id"], "CLASS": "ship",
                                   "SCORE": round(rnd.uniform(0.55, 0.98), 2), "MODEL": "mock-detector-1",
                                   "DETECTED_AT": plan["acquired"] + 4 * HOUR, "LENGTH_M": ship["length"], "WIDTH_M": ship["width"],
                                   "HEADING": round(ship["heading"] % 180, 1), "STATUS": "ok"},
                    "geometry": {"rings": [ship_ring(ship)]}})
    west, south, _, north = plan["box"]
    lon, lat = west + 0.004, (south + north) / 2
    out.append({"attributes": {"DET_ID": f"{plan['id']}-fp", "IMAGE_ID": plan["id"], "CLASS": "plane", "SCORE": 0.31, "MODEL": "mock-detector-1",
                               "DETECTED_AT": plan["acquired"] + 4 * HOUR, "STATUS": "ok"},
                "geometry": {"rings": [ship_ring({"lon": lon, "lat": lat, "heading": 0, "length": 40, "width": 40})]}})
    return out


# --- the services -----------------------------------------------------------------------------------------

S, I, D, T, F = "string", "integer", "double", "date", "smallinteger"
#: An ID attribute (識別符号).
CODE = {"type": S, "length": 64}
#: 1 件ごとの機密区分 (2026-12-23): a level's name of the settings' `classification`; empty in the sample (its table's).
LEVEL = {"SECURITY_LEVEL": {"type": S, "length": 64}, "SECURITY_CATEGORY": {"type": S, "length": 255}}

OBSERVATION_FIELDS = {
    "OBS_ID": {"type": S, "length": 64}, "IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": T, "OBJECT_ID": {"type": S, "length": 64},
    "OBJECT_NAME": S, "KIND": S, "ACTIVITY": S, "PRESENT": F, "NOTE": {"type": S, "length": 4000}, "LENGTH_M": D, "HEADING": D,
    "WIDTH_M": D, "PIXEL_X": D, "PIXEL_Y": D, "IMAGE_FILE": S, "SATELLITE": S, "QUANTITY": I, "BUILDING_ID": S,
    # 分類 ID・個体 ID (core/obs/class_ids.py, 2026-12-01).
    "CLASS_ID": {"type": S, "length": 64}, "MEMBER_ID": {"type": S, "length": 64}, "READ_KIND": S, "REVIEW_STATE": {"type": S, "length": 20}, "KIND_CANDIDATES": {"type": S, "length": 2000}, "CONFIDENCE": S, "OBSERVER": S, "UPDATED_BY": S, "CREATED_AT": T, "UPDATED_AT": T, "DELETED_AT": T, "PROJECT": S,
    "NAMED_AREA_OBJECTID": I, "UNSEEN_REASON": {"type": S, "length": 40},
    # The AI result a record was made from (core/obs/ai_origin.py, 2026-11-27).
    "SOURCE": {"type": S, "length": 20}, "AI_LAYER": S, "AI_RESULT_ID": {"type": S, "length": 64}, "AI_SCORE": D, "AI_MODEL": S,
    "AI_DETECTED_AT": T, "AI_CONTINUATION": S, **LEVEL,
}
#: As the enterprise geodatabase's attribute rule does (docs/arcgis-setup.md): the OBJECTID of the smallest named area holding the record.
OBSERVATION_RULES = [{"field": "NAMED_AREA_OBJECTID", "smallestContaining": "Alerts/3"}]
#: The named area layer (TBL_NAMED_AREA) with the attributes of the organisation's areas of interest (2026-11-24).
NAMED_AREA_FIELDS = {"NAME": S, "KIND": S, "ACTIVE": F, "NAME_EN": S, "KIND_EN": S, "NAMED_AREA_ID": S,
                     "AREA_USE": {"type": S, "length": 16}, "NAME_KANA": S, "NAME_ALIAS": {"type": S, "length": 1000},
                     "COUNTRY_CODE": {"type": S, "length": 8}, "CATEGORY_ID": {"type": S, "length": 64}, "PARENT_ID": S, "OWNER_GROUP": S,
                     "OWNER_TEAM_ID": CODE, "PRIORITY": I, "COLOR": {"type": S, "length": 32}, "NOTE": {"type": S, "length": 4000}}
#: 管理番号: the stand-in of the attribute rule on the Oracle sequence SEQ_NAMED_AREA_ID (docs/arcgis-setup.md).
NAMED_AREA_RULES = [{"field": "NAMED_AREA_ID", "sequence": {"prefix": "NA-", "digits": 6}}]
AREA_CATEGORY_FIELDS = {"CATEGORY_ID": {"type": S, "length": 64}, "CATEGORY_NAME": S, "CATEGORY_NAME_EN": S,
                        "PARENT_ID": {"type": S, "length": 64}, "SORT_ORDER": I, "COLOR": {"type": S, "length": 32}, "ACTIVE": F,
                        "NOTE": {"type": S, "length": 1000}}
AREA_FIELDS = {"AREA_ID": {"type": S, "length": 64}, "IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": T,
               "NOTE": {"type": S, "length": 4000}, "OBSERVER": S, "CREATED_AT": T, "UPDATED_AT": T, "DELETED_AT": T,
               "UNSEEN_REASON": {"type": S, "length": 40}, "SATELLITE": S,
               # A result judged wrong (誤検出, 2026-11-27).
               "SOURCE": {"type": S, "length": 20}, "AI_LAYER": S, "AI_RESULT_ID": {"type": S, "length": 64}, "AI_SCORE": D, "AI_MODEL": S,
               "AI_DETECTED_AT": T, **LEVEL}
TAXONOMY_FIELDS = {"PATH": {"type": S, "length": 1000}, "CLASS_ID": {"type": S, "length": 64}, "LEVELS": S, "NAME_LABEL": S, "MEMBERS": {"type": S, "length": 8000},
                   "SPECS": {"type": S, "length": 16000}, "LENGTH_M": D, "PHOTOS": {"type": S, "length": 8000}, "ACTIVITIES": {"type": S, "length": 2000},
                   # 可動部の平面図 (core/obs/parts.py, 2026-12-01).
                   "PART_PLAN": {"type": S, "length": 4000}, "SPEC_FIELDS": {"type": S, "length": 4000},
                   # 上の分類名も表示する階層 (2026-12-26).
                   "PARENT_NAME_LEVELS": {"type": S, "length": 1000}, "SORT_ORDER": I}
#: 観測記録の可動部 (TBL_OBS_PART, 2026-12-01): a part of a record a row (a table: no shape).
OBS_PART_FIELDS = {"OBS_ID": {"type": S, "length": 64}, "PART_ID": {"type": S, "length": 64}, "PART_NAME": {"type": S, "length": 100},
                   "PART_STATE": {"type": S, "length": 100}, "PART_ANGLE": D, "PART_VALUE": D, "PART_POS": D}
#: 観測記録の確認 (TBL_OBS_REVIEW, 2026-12-05): the queue and record of the reviews (a table: no shape).
OBS_REVIEW_FIELDS = {"REVIEW_ID": {"type": S, "length": 64}, "IMAGE_ID": S, "IMAGE_NAME": S, "AREA_ID": S, "AREA_NAME": S,
                     "AREA_SHAPE": {"type": S, "length": 4000}, "SUBJECT_USER": {"type": S, "length": 1000}, "STATE": {"type": S, "length": 20},
                     "SUBMITTED_AT": T, "REVIEWER": S, "TAKEN_AT": T, "DONE_AT": T, "RECORD_IDS": {"type": S, "length": 4000},
                     "FINDINGS": {"type": S, "length": 4000}, "CHECK_NOTES": {"type": S, "length": 1000}, "NOTE": {"type": S, "length": 2000},
                     "PREVIOUS_ID": {"type": S, "length": 1000}, "SELF_REVIEW": F}
#: 分類の既知の個体 (TBL_TAXONOMY_MEMBER): other names and specifications of the classification's individuals.
TAXONOMY_MEMBER_FIELDS = {"MEMBER_ID": {"type": S, "length": 64}, "CLASS_PATH": {"type": S, "length": 1000}, "MEMBER_NAME": S,
                          "ALIASES": {"type": S, "length": 1000}, "SPECS": {"type": S, "length": 16000}, "LENGTH_M": D, "PHOTOS": {"type": S, "length": 8000},
                          "NOTE": {"type": S, "length": 4000}, "SPEC_FIELDS": {"type": S, "length": 4000},
                          # この個体の平面図 (2026-12-23).
                          "PART_PLAN": {"type": S, "length": 4000}, "SORT_ORDER": I}
REQUEST_FIELDS = {
    "REQ_ID": {"type": S, "length": 64}, "REQ_NAME": S, "MANAGEMENT_NO": S, "IDENTIFICATION_NO": S, "REQUEST_GROUP": S, "CATEGORY": S, "ACHIEVE": S, "START_AT": T, "END_AT": T, "REPEAT": S, "STATUS": S,
    "PRIORITY": I, "BOOST": I, "KIND": S, "SERIES": S, "SATELLITES": S, "SENSOR_MODES": S, "OFF_NADIR_MIN": D, "OFF_NADIR_MAX": D,
    "INCIDENCE_MIN": D, "INCIDENCE_MAX": D, "LOOK_SIDE": S, "ORBIT_DIR": S, "RESOLUTION_MAX": D, "TIME_OF_DAY": S,
    "TIME_FROM": {"type": S, "length": 5}, "TIME_TO": {"type": S, "length": 5}, "CLOUD_NO_GO": I,
    "TIMES_MIN": I, "TIMES_MAX": I, "TIMES_GAP": D, "SYSTEMS": S, "SHAPE_KIND": S, "REQUESTER": S, "NOTE": {"type": S, "length": 4000}, "CREATED_AT": T, "UPDATED_AT": T,
    "NAMED_AREA_ID": S, "AREA_FOLLOW": F, "APPROVED_BY": S, "APPROVED_AT": T, "TEAM_ID": CODE,
}
HISTORY_FIELDS = {"RUN_ID": {"type": S, "length": 64}, "RUN_DATE": T, "TARGET_DAY": S, "TARGET_DATE": T, "REQ_ID": {"type": S, "length": 64},
                  "REQ_NAME": S, "MANAGEMENT_NO": S, "REQUESTER": S, "REQUEST_GROUP": S, "SYSTEM": S,
                  "SATELLITE": S, "PRIORITY_OUT": S, "CLOUD": D, "SCENES": I, "RESULT": S, "REASON": {"type": S, "length": 1000},
                  "OUTPUT_FILE": {"type": S, "length": 1000}, "CAPTURED": S, "IMAGE_ID": S, "BOOST_DONE": I,
                  "ADOPTION": S, "ADOPTION_REASON": {"type": S, "length": 1000}, "PLANNED_AT": T, "EXTERNAL_ID": S,
                  "ADOPTION_SOURCE": {"type": S, "length": 1000}, "MERGED_INTO": S, "SHOT_ID": {"type": S, "length": 64},
                  "OCCURRENCE": I, "LINK_ID": {"type": S, "length": 32}, "PART_NO": I, "NAMED_AREA_ID": S, "TEAM_ID": CODE}
SHOT_FIELDS = {"SHOT_ID": {"type": S, "length": 64}, "RUN_ID": {"type": S, "length": 64}, "RUN_DATE": T, "TARGET_DAY": S, "TARGET_DATE": T,
               "SYSTEM": S, "SATELLITE": S, "PASS_TIME": T, "OFF_NADIR": D, "INCIDENCE": D, "ORBIT_DIR": S, "LOOK_SIDE": S, "SCENES": I,
               "SHOT_COUNT": I, "COVERAGE": D, "REQ_ID": {"type": S, "length": 64}, "REQ_IDS": {"type": S, "length": 4000},
               "REQ_NAMES": {"type": S, "length": 4000}, "REQ_COUNT": I, "OUTPUT_FILE": {"type": S, "length": 1000},
               "USE_START": T, "USE_END": T, "PASS_ID": {"type": S, "length": 20},
               # 年間撮像上限 (2026-12-19: the practice and the dashboards' part count the shots per sensor and team).
               "SENSOR": S, "SENSOR_MODE": S, "CAPTURED": {"type": S, "length": 16}, "IMAGE_ID": S, "UNCOUNTED_SCENES": I,
               "UNCOUNTED_REASON": {"type": S, "length": 1000}, "REQUEST_GROUP": S, "TEAM_ID": CODE}
#: 年間撮像上限 (TBL_IMAGING_QUOTA, core/request/quota.py), the teams' shares of its years and their log (2026-12-19).
QUOTA_FIELDS = {"QUOTA_ID": CODE, "SENSOR": S, "SENSOR_MODE": S, "ANNUAL_LIMIT": I, "YEAR_START_MONTH": I, "INITIAL_USED": I, "COUNT_FROM": T,
                "NOTE": {"type": S, "length": 1000}}
QUOTA_SHARE_FIELDS = {"SENSOR": S, "SENSOR_MODE": S, "QUOTA_ID": CODE, "YEAR_START": {"type": S, "length": 16}, "REQUEST_GROUP": S, "SHARE_SCENES": I,
                      "TEAM_ID": CODE, "NOTE": {"type": S, "length": 1000}, "CREATED_DATE": T, "CREATED_USER": S, "UPDATED_DATE": T, "UPDATED_USER": S}
QUOTA_LOG_FIELDS = {"LOG_ID": {"type": S, "length": 64}, "SENSOR": S, "SENSOR_MODE": S, "QUOTA_ID": CODE, "YEAR_START": {"type": S, "length": 16},
                    "ACTION": {"type": S, "length": 16}, "FROM_GROUP": S, "TO_GROUP": S, "SCENES": I, "SHARES": {"type": S, "length": 4000},
                    "REASON": {"type": S, "length": 1000}, "ACTOR": S, "ACTED_AT": T, "FROM_TEAM_ID": CODE, "TO_TEAM_ID": CODE,
                    "CREATED_DATE": T, "CREATED_USER": S, "UPDATED_DATE": T, "UPDATED_USER": S}
#: 依頼の範囲の変更記録 (TBL_REQUEST_AREA_CHANGE, 地域の形に合わせる): with the edit tracking attributes (who and when).
AREA_CHANGE_FIELDS = {"CHANGE_ID": {"type": S, "length": 64}, "NAMED_AREA_ID": S, "REQ_ID": {"type": S, "length": 64}, "REQ_NAME": S,
                      "CHANGE_ACTION": {"type": S, "length": 16}, "REASON": {"type": S, "length": 1000},
                      "CREATED_DATE": T, "CREATED_USER": S, "UPDATED_DATE": T, "UPDATED_USER": S}
#: 管理番号リスト (TBL_NAMED_AREA_LIST, TBL_NAMED_AREA_LIST_ITEM; core/area_lists.py, 2026-12-04).
AREA_LIST_FIELDS = {"LIST_ID": {"type": S, "length": 64}, "LIST_NAME": S, "SHARE_LEVEL": {"type": S, "length": 16}, "TEAM_NAME": S,
                    "OWNER_USER": S, "NOTE": {"type": S, "length": 1000}, "TEAM_ID": CODE}
AREA_LIST_ITEM_FIELDS = {"LIST_ID": {"type": S, "length": 64}, "NAMED_AREA_ID": S, "SORT_ORDER": I}
GROUP_FIELDS = {"GROUP_NAME": S, "MEMBERS": {"type": S, "length": 4000}, "SORT_ORDER": I, "ACTIVE": F, "NOTE": {"type": S, "length": 1000},
                "PARENT_GROUP": S, "PORTAL_GROUP": {"type": S, "length": 64}, "COORDINATOR_GROUP": {"type": S, "length": 64},
                "COORDINATORS": {"type": S, "length": 4000}, "DOUBLE_CHECK": F, "TEAM_ID": CODE, "PARENT_TEAM_ID": CODE}
#: チームの識別符号, numbered as the database's rule does (tools/arcgis/assign_ids.py), and the sample teams'.
GROUP_RULES = [{"field": "TEAM_ID", "sequence": {"prefix": "TEAM-", "digits": 6}}]
TEAM_IDS = {"第1班": "TEAM-000001", "第2班": "TEAM-000002", "旧体制": "TEAM-000003"}
#: 撮像依頼の承認の記録 (TBL_REQUEST_APPROVAL, core/request/approval.py, 2026-12-05).
APPROVAL_FIELDS = {"APPROVAL_ID": {"type": S, "length": 64}, "REQ_ID": {"type": S, "length": 64}, "REQ_NAME": S, "REQUEST_GROUP": S,
                   "ACTION": {"type": S, "length": 32}, "ACTOR": S, "ACTED_AT": T, "NOTE": {"type": S, "length": 1000},
                   "CHANGES": {"type": S, "length": 4000}, "TEAM_ID": CODE,
                   "CREATED_DATE": T, "CREATED_USER": S, "UPDATED_DATE": T, "UPDATED_USER": S}


def _year_start(now: float, month: int) -> str:
    """The first day of the quota year (starting in `month`) that today (JST) falls in: 「2026-04-01」."""
    from datetime import date, datetime, timedelta, timezone

    today = datetime.fromtimestamp(now / 1000, tz=timezone(timedelta(hours=9))).date()
    return date(today.year if today.month >= month else today.year - 1, month, 1).isoformat()


def _user() -> str:
    """The user name the plugin goes by (USERNAME, as editTracking), so that 「自分のグループ」 has a group in the mock."""
    try:
        return os.environ.get("USERNAME") or getpass.getuser()
    except Exception:  # noqa: BLE001
        return "mock"

def _owned(area: dict) -> dict:
    """An area's attributes with the ID of the team that has it."""
    return {**area, "OWNER_TEAM_ID": TEAM_IDS[area["OWNER_GROUP"]]} if "OWNER_GROUP" in area else area


def _area_lists() -> tuple[list, list]:
    """
    The sample 管理番号リスト: one for everyone, one for the team 第1班 (the user's), one of the user's own (with a
    管理番号 the named areas lack: 「見つからない」).
    """
    lists = [(str(uuid.UUID(int=9500)), "横須賀の定点", "全員", "", "モック", "毎日見る港と施設", ["NA-000101", "NA-000102", "NA-000103"]),
             (str(uuid.UUID(int=9501)), "東京湾の広域", "チーム", "第1班", "モック", "", ["NA-000001", "NA-000101"]),
             (str(uuid.UUID(int=9502)), "自分の確認用", "個人", "", _user(), "練習用", ["NA-000102", "NA-999999"])]
    rows = [{"attributes": {"LIST_ID": i, "LIST_NAME": n, "SHARE_LEVEL": s, "TEAM_NAME": t or None, "TEAM_ID": TEAM_IDS.get(t), "OWNER_USER": o, "NOTE": note or None}}
            for i, n, s, t, o, note, _ids in lists]
    items = [{"attributes": {"LIST_ID": i, "NAMED_AREA_ID": a, "SORT_ORDER": k}}
             for i, *_rest, ids in lists for k, a in enumerate(ids, start=1)]
    return rows, items


ALERT_RULE_FIELDS = {"KIND": {"type": S, "length": 1000}, "ACTIVITIES": {"type": S, "length": 2000}, "MIN_CONFIDENCE": S, "GEOFENCE_NAME": S, "GEOFENCE_ID": CODE,
                     "ACTIVE": F, "NOTE": {"type": S, "length": 1000}, "WEIGHT": D, "PART_NAME": {"type": S, "length": 100},
                     "PART_STATES": {"type": S, "length": 1000}, "PART_CHANGE": F, "PART_TURN_DEG": D}
ALERT_LOG_FIELDS = {"OBS_ID": {"type": S, "length": 64}, "REPORT_NAME": S, "TEXT": {"type": S, "length": 4000}, "REPORTED_AT": T,
                    "REPORTED_BY": S, "BATCH_ID": {"type": S, "length": 64}, "MANUAL": F, "KIND": S,
                    "ITEM_TYPE": {"type": S, "length": 32}, **LEVEL}
#: 通報条件 (alertReports.rules): ships moving in the 横須賀 geofence, and every aircraft.
ALERT_RULES = [
    {"KIND": "船舶", "ACTIVITIES": "航行,入港,出港", "MIN_CONFIDENCE": "推定", "GEOFENCE_NAME": "横須賀", "GEOFENCE_ID": "GF-000001", "ACTIVE": 1, "NOTE": "港内の船舶の動き",
     "WEIGHT": 1.0},
    {"KIND": "航空機", "ACTIVITIES": "*", "MIN_CONFIDENCE": "", "GEOFENCE_NAME": "", "ACTIVE": 1, "NOTE": "航空機", "WEIGHT": 0.6},
    {"KIND": "車両", "ACTIVITIES": "集積", "MIN_CONFIDENCE": "確定", "GEOFENCE_NAME": "*", "ACTIVE": 0, "NOTE": "（停止中の条件の例）"},
]

#: 地名 (alertReports.namedAreas): nested areas around the sample (the smallest one holding a record is its place),
#: with the organisation's management number (NAMED_AREA_ID).
NAMED_AREAS = [
    ("東京湾", "海域", (139.60, 35.00, 140.10, 35.70), "Tokyo Bay", "Sea area", "NA-000001"),
    ("横須賀港", "港", (139.70, 35.26, 139.80, 35.34), "Port of Yokosuka", "Port", "NA-000101"),
    ("横須賀本港", "施設", (139.735, 35.285, 139.765, 35.315), "Yokosuka Main Port", "Facility", "NA-000102"),
]
#: The same rows' attributes of the organisation's areas of interest (共有の関心地域, 2026-11-24), by name, and one more
#: area of interest only (用途 関心地域: not a place of records), with no 管理番号 (the server's stand-in of the rule on
#: SEQ_NAMED_AREA_ID numbers it as it starts: NA-000103).
NAMED_AREA_EXTRA = {
    "東京湾": {"AREA_USE": "地名", "NAME_KANA": "とうきょうわん", "COUNTRY_CODE": "JP"},
    "横須賀港": {"AREA_USE": "両方", "NAME_KANA": "よこすかこう", "NAME_ALIAS": "Yokosuka, 横須賀", "COUNTRY_CODE": "JP",
                 "CATEGORY_ID": "PORT", "PARENT_ID": "NA-000001", "OWNER_GROUP": "第1班", "PRIORITY": 300},
    "横須賀本港": {"AREA_USE": "両方", "NAME_KANA": "よこすかほんこう", "COUNTRY_CODE": "JP", "CATEGORY_ID": "PORT-NAVAL",
                   "PARENT_ID": "NA-000101", "OWNER_GROUP": "第1班", "PRIORITY": 100, "NOTE": "定点（毎日）"},
}
ORG_AREAS = [
    ("長浦港", (139.735, 35.300, 139.750, 35.312), {"AREA_USE": "関心地域", "NAME_KANA": "ながうらこう", "COUNTRY_CODE": "JP",
                                                    "CATEGORY_ID": "PORT-NAVAL", "PARENT_ID": "NA-000101", "OWNER_GROUP": "第2班",
                                                    "PRIORITY": 200, "NOTE": "モックの共有の関心地域（管理番号は保存時に付番）"}),
]
#: 地域のカテゴリー (TBL_AREA_CATEGORY): id, name, English name, parent, order, colour.
AREA_CATEGORIES = [
    ("PORT", "港湾", "Port", "", 1, "#0ea5e9"),
    ("PORT-NAVAL", "軍港", "Naval port", "PORT", 1, "#1d4ed8"),
    ("AIRPORT", "空港・飛行場", "Airfield", "", 2, "#a855f7"),
    ("INDUSTRY", "工業地帯", "Industrial area", "", 3, "#f59e0b"),
    # 建物の用途 (TBL_BUILDING.CATEGORY_ID; the English names are OSM's building values, matched on import).
    ("BUILDING", "建物", "building", "", 4, "#64748b"),
    ("WAREHOUSE", "倉庫", "warehouse", "BUILDING", 1, "#78716c"),
    ("HANGAR", "格納庫", "hangar", "BUILDING", 2, "#475569"),
]
#: The countries (a rough box around Japan's islands and seas): code, name, English name, box.
COUNTRIES = [("JP", "日本", "Japan", (122.9, 24.0, 146.0, 45.6))]

ASSIGNMENT_FIELDS = {"IMAGE_ID": {"type": S, "length": 255}, "IMAGE_NAME": S, "IMAGE_TIME": T, "ASSIGNEE": S, "STATUS": S,
                     "NOTE": {"type": S, "length": 2000}, "TAKEN_AT": T, "DONE_AT": T}
#: 画像の評価 (TBL_IMAGE_REVIEW, 2026-11-24): one row per image × named area, its shape the named area's part the image shows.
REVIEW_FIELDS = {"REVIEW_ID": {"type": S, "length": 64}, "IMAGE_ID": {"type": S, "length": 255}, "IMAGE_NAME": S, "IMAGE_TIME": T,
                 "SATELLITE": S, "NAMED_AREA_ID": S, "NAMED_AREA_NAME": S, "RATING": {"type": S, "length": 16}, "VISIBLE_PCT": D,
                 "REASONS": {"type": S, "length": 1000}, "NOTE": {"type": S, "length": 2000}, "REVIEWED_BY": S, "REVIEWED_AT": T}
#: 判読済み (TBL_IMAGE_DONE, 2026-12-18): 新着画像's mark, one row per person and image.
DONE_FIELDS = {"IMAGE_ID": {"type": S, "length": 255}, "CATALOG_NAME": S, "SENSOR": S, "IMAGE_TIME": T, "DONE_USER": S, "DONE_AT": T}
HANDOVER_FIELDS = {"TEXT": {"type": S, "length": 100000}, "MEMO": {"type": S, "length": 4000}, "PERIOD_START": T, "PERIOD_END": T,
                   "WRITTEN_AT": T, "WRITTEN_BY": S, **LEVEL}
EVENT_FIELDS = {"EVENT_ID": {"type": S, "length": 64}, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T,
                "NOTE": {"type": S, "length": 4000}}
EVENT_LINK_FIELDS = {"EVENT_ID": {"type": S, "length": 64}, "ITEM_TYPE": S, "ITEM_ID": {"type": S, "length": 128},
                     "ITEM_LABEL": {"type": S, "length": 1000}, "ITEM_TIME": T, "SOURCE": {"type": S, "length": 1000},
                     "NOTE": {"type": S, "length": 4000}, **LEVEL}
#: 出典つきの参考情報 (TBL_REFERENCE_INFO, 2026-11-24): one point per info, and its links (TBL_REFERENCE_LINK).
REFERENCE_FIELDS = {"INFO_ID": {"type": S, "length": 64}, "TITLE": S, "INFO_TIME": T, "PUBLISHED_AT": T, "SOURCE": S,
                    "SOURCE_REF": {"type": S, "length": 1000}, "RELIABILITY": {"type": S, "length": 64},
                    "SUMMARY": {"type": S, "length": 4000}, "KIND": {"type": S, "length": 1000}, "NAMED_AREA_ID": S,
                    "NOTE": {"type": S, "length": 2000}, **LEVEL}
REFERENCE_LINK_FIELDS = {"INFO_ID": {"type": S, "length": 64}, "ITEM_TYPE": {"type": S, "length": 16}, "ITEM_ID": S, "LABEL": S}
#: 関心地域・地点 (both layers alike; the owner is the plugin's user name).
INTEREST_FIELDS = {"INTEREST_ID": {"type": S, "length": 64}, "INTEREST_NAME": S, "OWNER_USER": S, "COLOR": {"type": S, "length": 32},
                   "NOTE": {"type": S, "length": 4000}}
DASHBOARD_FIELDS = {"DASHBOARD_ID": {"type": S, "length": 64}, "TITLE": S, "DESCRIPTION": {"type": S, "length": 1000},
                    "LAYOUT": {"type": S, "length": 100000}, "OWNER_USER": S, "SHARED": F, "REVISION": I,
                    "SHARED_WITH": {"type": S, "length": 4000}, "PUBLISH_MODE": {"type": S, "length": 16}, "ASKED_BY": S, "ASKED_AT": T,
                    "RETURNED_BY": S, "RETURNED_AT": T, "REVIEW_NOTE": {"type": S, "length": 1000}}
_DASHBOARD_ID = {"type": S, "length": 64}
DASHBOARD_COMMENT_FIELDS = {"COMMENT_ID": _DASHBOARD_ID, "DASHBOARD_ID": _DASHBOARD_ID, "PANEL_ID": _DASHBOARD_ID, "PANEL_TITLE": S,
                            "PARENT_ID": _DASHBOARD_ID, "BODY": {"type": S, "length": 2000}, "VIEW_STATE": {"type": S, "length": 20000},
                            "AUTHOR_USER": S, "COMMENTED_AT": T, "RESOLVED_USER": S, "RESOLVED_AT": T}
DASHBOARD_REVISION_FIELDS = {"DASHBOARD_ID": _DASHBOARD_ID, "REVISION": I, "TITLE": S, "DESCRIPTION": {"type": S, "length": 1000},
                             "LAYOUT": {"type": S, "length": 100000}, "CHANGES": {"type": S, "length": 2000}, "SAVED_USER": S, "SAVED_AT": T,
                             "APPROVED_BY": S}
DASHBOARD_METRIC_FIELDS = {"METRIC_ID": _DASHBOARD_ID, "REVISION": I, "ITEM_KIND": {"type": S, "length": 16}, "METRIC_NAME": _DASHBOARD_ID,
                           "SOURCE_ID": _DASHBOARD_ID, "DEFINITION": {"type": S, "length": 100000}, "KEY_COLUMN": S, "TIME_COLUMN": S,
                           "UNIT_NAME": _DASHBOARD_ID, "DECIMAL_PLACES": I, "DESCRIPTION": {"type": S, "length": 1000},
                           "STATUS": {"type": S, "length": 16}, "REASON": {"type": S, "length": 1000}, "SAVED_USER": S, "SAVED_AT": T}
DASHBOARD_EDITING_FIELDS = {"EDITING_ID": _DASHBOARD_ID, "DASHBOARD_ID": _DASHBOARD_ID, "EDIT_USER": S, "STARTED_AT": T, "SEEN_AT": T}
#: チケット管理's tables (core/tickets/tables.py, 2026-12-27), by their layer's number: (the settings' key, the name). Their
#: attributes are texts of 255 letters but for those of _TICKET_TYPES (docs/admin/esri-tables.md).
TICKET_LAYERS = (("url", "チケット"), ("projects", "チケットのプロジェクト"), ("options", "チケットの状態・種類・部品"), ("comments", "チケットのコメント"),
                 ("changes", "チケットの変更の記録"), ("links", "チケットのつながり"), ("watches", "チケットのウォッチ"), ("works", "チケットの作業時間"),
                 ("plans", "スプリント・リリース"), ("settings", "チケットの設定"))
_TICKET_TIMES = frozenset({"REPORTED_AT", "START_AT", "DUE_AT", "END_AT", "RESPONSE_DUE_AT", "RESPONDED_AT", "RESOLVE_DUE_AT", "CLOSED_AT", "PAUSED_AT",
                           "ACTIVITY_AT", "COMMENTED_AT", "EDITED_AT", "ACTED_AT", "LINKED_AT", "READ_AT", "WORKED_AT", "LAST_RUN_AT"})
_TICKET_TYPES = {
    **{n: T for n in _TICKET_TIMES}, **{n: D for n in ("ESTIMATE_HOURS", "PAUSED_MIN", "RANK_ORDER", "SPENT_HOURS", "WORK_HOURS")},
    **{n: I for n in ("ITEM_LIMIT", "REVISION", "SAME_COUNT", "SORT_ORDER")},
    **{n: F for n in ("ACTIVE", "ARCHIVED", "CREATE_ALL", "PAUSES_CLOCK", "SAME_ERROR", "SHARED", "WATCHING", "WORK_ALL")},
    **{n: {"type": S, "length": 16} for n in ("ACTION", "APPROVAL_STATE", "COLOR_CODE", "ERROR_CODE", "IMPACT", "ITEM_KIND", "LINK_TYPE", "OPTION_TYPE",
                                              "PLAN_TYPE", "PRIORITY", "SETTING_TYPE", "STATE_CLASS", "STATUS", "TEMPLATE_KIND", "VIEW_MODE")},
    **{n: {"type": S, "length": 1000} for n in ("ATTACHMENT_IDS", "ITEM_NAME", "LABELS", "NOTE")},
    **{n: {"type": S, "length": 2000} for n in ("DESCRIPTION", "GOAL")},
    **{n: {"type": S, "length": 4000} for n in ("CREATE_TEAM_IDS", "MANAGER_USERS", "MENTIONS", "WORK_TEAM_IDS")},
    **{n: {"type": S, "length": 20000} for n in ("BODY", "CHANGES", "CUSTOM_VALUES", "RELEASE_NOTE")},
    **{n: {"type": S, "length": 100000} for n in ("CONTEXT_INFO", "DEFINITION")}}


def ticket_layers(user: str, with_features: bool) -> list[dict]:
    """The layers of チケット管理, with one project (its id FEEDBACK_PROJECT: 「不具合・要望の連絡」's) made of the template 「開発管理」."""
    from ..tickets import templates
    from ..tickets.tables import TABLES

    rows: dict[str, list[dict]] = {}
    if with_features:
        f, o = TABLES["projects"], TABLES["options"]
        rows["projects"] = [{"attributes": {
            f["id"]: FEEDBACK_PROJECT, f["name"]: "MIKAGE の不具合・要望", f["description"]: "「不具合・要望の連絡」から届いたものを直すまで（サンプル）",
            f["color"]: "#2257c9", f["template"]: "DEV", f["createAll"]: 1, f["workAll"]: 1, f["viewMode"]: "ALL", f["managers"]: user, f["owner"]: user,
            f["archived"]: 0, f["order"]: 1, f["revision"]: 1}}]
        rows["options"] = [{"attributes": {
            o["id"]: f"TO-SAMPLE{i:02d}", o["project"]: FEEDBACK_PROJECT, o["type"]: c.type, o["name"]: c.name, o["color"]: c.color, o["order"]: i,
            o["stateClass"]: c.state_class or None, o["pauses"]: 1 if c.pauses else 0, o["active"]: 1}}
            for i, c in enumerate(templates.BY_ID["DEV"].choices, 1)]
    return [{"id": i, "name": name, "fields": {n: _TICKET_TYPES.get(n, S) for n in TABLES[key].values()}, "features": rows.get(key, []),
             # (The number people read: in ArcGIS a sequence's attribute rule, tools/arcgis/assign_ids.py. The files are the layer's attachments.)
             **({"hasAttachments": True, "attributeRules": [{"field": "TICKET_NO", "sequence": {"prefix": "TKT-", "digits": 6}}]} if key == "url" else {})}
            for i, (key, name) in enumerate(TICKET_LAYERS)]


#: 汎用通知 (TBL_NOTICE, core/notice_table.py, 2026-12-28).
NOTICE_FIELDS = {"NOTICE_ID": _DASHBOARD_ID, "EVENT_KEY": S, "NOTICE_KIND": {"type": S, "length": 32}, "TARGET_KIND": {"type": S, "length": 16},
                 "TARGET_ID": S, "TITLE": {"type": S, "length": 500}, "BODY": {"type": S, "length": 2000}, "ITEM_KIND": {"type": S, "length": 32},
                 "ITEM_ID": S, "SECURITY_LEVEL": {"type": S, "length": 64}, "SECURITY_CATEGORY": S, "ACTOR_USER": S, "NOTICED_AT": T, "MAILED_AT": T}
#: The sample's project of tickets.
FEEDBACK_PROJECT = "TP-FEEDBACK"
#: 機能の使われ方 (TBL_FEATURE_USE, 2026-11-28): sums by day, person (a random id) and feature; no edit tracking attributes
#: (they would hold the user name).
FEATURE_USE_FIELDS = {"USE_DATE": T, "USER_KEY": {"type": S, "length": 32}, "ROLE_NAMES": S, "DOCK_NAME": S, "FEATURE_NAME": S,
                      "PLACE_KIND": {"type": S, "length": 16}, "USE_COUNT": I, "USE_MINUTES": D,
                      "PLUGIN_VERSION": {"type": S, "length": 32}, "SEND_ID": {"type": S, "length": 32}}
#: The layers made without the edit tracking attributes (service, layer id).
NO_EDIT_FIELDS = {("Usage", 0)}

#: 備考の単語集 (one word per row: other spellings, readings and 大分類 with commas between them).
GLOSSARY_FIELDS = {"TERM": S, "VARIANTS": {"type": S, "length": 1000}, "READING": S, "ROOT_KIND": {"type": S, "length": 1000},
                   "DESCRIPTION": {"type": S, "length": 1000}, "SORT_ORDER": I}
GLOSSARY_ROWS = [
    ("入港", "入航,入湊", "にゅうこう", "船舶", "港に入る", 1),
    ("入港直後", "", "にゅうこうちょくご", "船舶", "入港して間もない", 2),
    ("出港", "出航,出湊", "しゅっこう", "船舶", "港を出る", 3),
    ("岸壁係留", "接岸,着岸", "がんぺきけいりゅう", "船舶", "岸壁に係留している", 4),
    ("錨泊", "投錨,びょうはく", "びょうはく", "船舶", "錨を下ろして停泊", 5),
    ("タグボート", "タグ,曳船", "たぐぼーと", "船舶", "", 6),
    ("駐機", "", "ちゅうき", "航空機", "駐機場に止まっている", 1),
    ("誘導路", "", "ゆうどうろ", "航空機", "", 2),
    ("エプロン", "駐機場", "えぷろん", "航空機", "", 3),
    ("雲で不明瞭", "雲で見えず,雲で判読不可", "くもでふめいりょう", "", "雲で一部が見えない", 10),
    ("影で不明瞭", "", "かげでふめいりょう", "", "影で一部が見えない", 11),
    ("前回画像と同じ位置", "", "ぜんかいがぞうとおなじいち", "", "", 12),
    ("AIS", "ＡＩＳ信号", "えーあいえす", "", "船舶自動識別装置", 13),
]

#: Every layer's tracking fields (the plugin's editTracking defaults: when and who added / updated).
EDIT_FIELDS = {"CREATED_DATE": T, "CREATED_USER": S, "UPDATED_DATE": T, "UPDATED_USER": S}

#: 建物台帳と見通し (TBL_BUILDING_OPENING, TBL_SIGHT_TARGET, TBL_BUILDING, TBL_BUILDING_3D, TBL_BUILDING_AREA_LINK, TBL_BUILDING_CHANGE;
#: core/buildings.py, core/plan/sight_data.py).
SIGHT_OPENING_FIELDS = {"OPENING_ID": {"type": S, "length": 64}, "OPENING_NAME": S, "OPENING_KIND": {"type": S, "length": 16},
                        "BUILDING_ID": {"type": S, "length": 64}, "FACING_AZIMUTH": D, "BOTTOM_HEIGHT_M": D, "TOP_HEIGHT_M": D,
                        "OPEN_STATE": {"type": S, "length": 8}, "STATE_DATE": T, "STATE_SOURCE": S, "NOTE": {"type": S, "length": 1000}}
SIGHT_TARGET_FIELDS = {"TARGET_ID": {"type": S, "length": 64}, "TARGET_NAME": S, "TARGET_HEIGHT_M": D, "OPENING_ID": {"type": S, "length": 64},
                       "BLOCK_DISTANCE_M": D, "BLOCK_HEIGHT_M": D, "NAMED_AREA_ID": {"type": S, "length": 64}, "NOTE": {"type": S, "length": 1000}}
BUILDING_FIELDS = {"BUILDING_ID": {"type": S, "length": 64}, "BUILDING_NAME": S, "CATEGORY_ID": {"type": S, "length": 64},
                   "BUILDING_STATE": {"type": S, "length": 16}, "STATE_DATE": T, "HEIGHT_M": D, "EAVE_HEIGHT_M": D, "LEVELS": I,
                   "BASE_ELEVATION": D, "HEIGHT_SOURCE": S, "MANUAL_FIELDS": S, "SOURCE": S, "SOURCE_DATE": T, "NOTE": {"type": S, "length": 2000},
                   "ROOF_SHAPE": {"type": S, "length": 16}, "ROOF_DIRECTION": D}
BUILDING_CHANGE_FIELDS = {"CHANGE_ID": {"type": S, "length": 64}, "BUILDING_ID": {"type": S, "length": 64}, "FIELD_NAME": {"type": S, "length": 64},
                          "OLD_VALUE": {"type": S, "length": 2000}, "NEW_VALUE": {"type": S, "length": 2000}, "CHANGE_SOURCE": S, "IMAGE_ID": S}
BUILDING3D_FIELDS = {"BUILDING_ID": {"type": S, "length": 64}, "BUILDING_NAME": S, "LOD": I, "BASE_ELEVATION": D, "SOURCE": S, "SOURCE_DATE": T}
AREA_LINK_FIELDS = {"BUILDING_ID": {"type": S, "length": 64}, "NAMED_AREA_ID": {"type": S, "length": 64}, "LINK_KIND": {"type": S, "length": 16},
                    "SOURCE": S, "NOTE": {"type": S, "length": 1000}}
#: 組織台帳 (TBL_ORGANIZATION) and its links (TBL_ORG_LINK; core/organizations.py, 2026-11-30): the other side's units and companies.
ORG_FIELDS = {"ORG_ID": {"type": S, "length": 64}, "ORG_NAME": S, "ORG_NAME_EN": S, "NAME_KANA": S, "NAME_ALIAS": {"type": S, "length": 1000},
              "PARENT_ID": {"type": S, "length": 64}, "ORG_KIND": {"type": S, "length": 64}, "COUNTRY_CODE": {"type": S, "length": 8},
              "ACTIVE": F, "SORT_ORDER": I, "NOTE": {"type": S, "length": 4000}}
ORG_LINK_FIELDS = {"LINK_ID": {"type": S, "length": 64}, "ORG_ID": {"type": S, "length": 64}, "ITEM_TYPE": {"type": S, "length": 16},
                   "ITEM_ID": S, "ITEM_LABEL": S, "LINK_KIND": {"type": S, "length": 32}, "START_AT": T, "END_AT": T, "SOURCE": S,
                   "NOTE": {"type": S, "length": 2000}}
#: id, name, English name, reading, other names, parent, kind, country, order, note.
ORGANIZATIONS = [
    ("ORG-SAMPLE01", "サンプル海軍", "Sample Navy", "さんぷるかいぐん", "", "", "軍", "JP", 1, "練習用の組織"),
    ("ORG-SAMPLE02", "第1支援群", "1st Support Group", "だいいちしえんぐん", "1SG", "ORG-SAMPLE01", "軍", "JP", 1, ""),
    ("ORG-SAMPLE03", "第2支援群", "2nd Support Group", "だいにしえんぐん", "2SG", "ORG-SAMPLE01", "軍", "JP", 2, ""),
    ("ORG-SAMPLE04", "サンプル造船", "Sample Shipbuilding", "さんぷるぞうせん", "", "", "企業", "JP", 2, "□□ の改修を請け負う"),
]


def org_links(now: int) -> list[dict]:
    """The sample links: □□ (its 所属 text is empty: linked here) and its yard, 横須賀本港 and the warehouse of the 1st group
    (△△ keeps a 所属 written as text before, shown read only)."""
    rows = [("ORG-SAMPLE03", "member", str(uuid.UUID(int=9001)), "□□", "所属", None),
            ("ORG-SAMPLE04", "member", str(uuid.UUID(int=9001)), "□□", "関連", now - 200 * DAY),
            ("ORG-SAMPLE02", "namedArea", "NA-000102", "横須賀本港", "拠点", None),
            ("ORG-SAMPLE02", "building", "BLD-0001", "倉庫（サンプル）", "使用", None)]
    return [{"attributes": {"LINK_ID": str(uuid.UUID(int=9400 + k)), "ORG_ID": o, "ITEM_TYPE": t, "ITEM_ID": i, "ITEM_LABEL": label,
                            "LINK_KIND": kind, "START_AT": start, "END_AT": None, "SOURCE": "モック", "NOTE": None}}
            for k, (o, t, i, label, kind, start) in enumerate(rows)]


#: Where the sample buildings stand (横須賀本港, NA-000102): metres east and north of it below.
SIGHT_ORIGIN = (139.7550, 35.2950)


def _sight_at(x: float, y: float) -> list[float]:
    k = 111320.0 * math.cos(SIGHT_ORIGIN[1] * math.pi / 180)
    return [round(SIGHT_ORIGIN[0] + x / k, 8), round(SIGHT_ORIGIN[1] + y / 110574.0, 8)]


def _sight_ring(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [_sight_at(x, y) for x, y in ((x0, y0), (x0, y1), (x1, y1), (x1, y0), (x0, y0))]


def sight_hangar() -> dict:
    """
    The sample LOD3 building (a hangar 30 × 20 m, 15 m high, south of the
    warehouse) as a multipatch's rings with z: its walls and roof, a door
    10 m wide and 8 m high in its north wall as a hole (an inner ring).
    """
    x0, y0, x1, y1, top = -15.0, -60.0, 15.0, -40.0, 15.0

    def ring(points):
        out = [_sight_at(x, y) + [z] for x, y, z in points]
        return out + [out[0]]

    walls = [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]
    rings = []
    for (ax, ay), (bx, by) in walls:
        rings.append(ring([(ax, ay, 0.0), (bx, by, 0.0), (bx, by, top), (ax, ay, top)]))
        if ay == y1 and by == y1:
            # The door (from 0.1 m: a hole inside the wall's ring).
            rings.append(ring([(5.0, y1, 0.1), (-5.0, y1, 0.1), (-5.0, y1, 8.0), (5.0, y1, 8.0)]))
    rings.append(ring([(x0, y0, top), (x1, y0, top), (x1, y1, top), (x0, y1, top)]))
    rings.append(ring([(x0, y0, 0.0), (x0, y1, 0.0), (x1, y1, 0.0), (x1, y0, 0.0)]))
    return {"hasZ": True, "rings": rings}


def sight_features(now: int) -> dict:
    """The sample rows of the ledger's and 見通し's tables: a warehouse, its neighbour and a hangar (the ledger, the hangar also 3D), a change, an opening and a target."""
    opening_id, target_id = str(uuid.UUID(int=9300)).upper(), str(uuid.UUID(int=9301)).upper()
    # The ledger (TBL_BUILDING): the warehouse, its neighbour (its height put right by hand) and the hangar (its outline; 3D below).
    ledger = [
        {"attributes": {"BUILDING_ID": "BLD-0001", "BUILDING_NAME": "倉庫（サンプル）", "CATEGORY_ID": "WAREHOUSE", "BUILDING_STATE": "使用中",
                        "HEIGHT_M": 10.0, "EAVE_HEIGHT_M": 9.0, "LEVELS": 2, "BASE_ELEVATION": 3.0, "HEIGHT_SOURCE": "モック",
                        "SOURCE": "モック", "SOURCE_DATE": now - 30 * DAY, "ROOF_SHAPE": "切妻"},
         "geometry": {"rings": [_sight_ring(-20.0, -10.0, 20.0, 10.0)]}},
        {"attributes": {"BUILDING_ID": "BLD-0002", "BUILDING_NAME": "隣の建物（サンプル）", "CATEGORY_ID": "BUILDING", "BUILDING_STATE": "使用中",
                        "HEIGHT_M": 12.0, "LEVELS": 3, "BASE_ELEVATION": 3.0, "HEIGHT_SOURCE": "画像の影から（モック）", "MANUAL_FIELDS": "HEIGHT_M",
                        "SOURCE": "モック", "SOURCE_DATE": now - 30 * DAY},
         "geometry": {"rings": [_sight_ring(35.0, -15.0, 65.0, 15.0)]}},
        {"attributes": {"BUILDING_ID": "BLD-0003", "BUILDING_NAME": "格納庫（サンプル、LOD3）", "CATEGORY_ID": "HANGAR", "BUILDING_STATE": "使用中",
                        "HEIGHT_M": 15.0, "BASE_ELEVATION": 3.0, "HEIGHT_SOURCE": "モック", "SOURCE": "モック", "SOURCE_DATE": now - 30 * DAY},
         "geometry": {"rings": [_sight_ring(-15.0, -60.0, 15.0, -40.0)]}},
    ]
    changes = [{"attributes": {"CHANGE_ID": str(uuid.UUID(int=9302)).upper(), "BUILDING_ID": "BLD-0002", "FIELD_NAME": "HEIGHT_M",
                               "OLD_VALUE": "9", "NEW_VALUE": "12", "CHANGE_SOURCE": "画像の影から（モック）",
                               "CREATED_DATE": now - 5 * DAY, "CREATED_USER": "モック"}}]
    hangar = [{"attributes": {"BUILDING_ID": "BLD-0003", "BUILDING_NAME": "格納庫（サンプル、LOD3）", "LOD": 3, "BASE_ELEVATION": 3.0,
                              "SOURCE": "モック", "SOURCE_DATE": now - 30 * DAY},
               "geometry": sight_hangar()}]
    openings = [{"attributes": {"OPENING_ID": opening_id, "OPENING_NAME": "倉庫の東の軒下", "OPENING_KIND": "軒下", "BUILDING_ID": "BLD-0001",
                                "FACING_AZIMUTH": 90.0, "BOTTOM_HEIGHT_M": 7.0, "TOP_HEIGHT_M": 9.5, "OPEN_STATE": "開",
                                "STATE_DATE": now - 3 * DAY, "STATE_SOURCE": "モックの画像", "NOTE": "練習用の開口部"},
                 "geometry": {"paths": [[_sight_at(20.0, -6.0), _sight_at(20.0, 6.0)]]}}]
    targets = [{"attributes": {"TARGET_ID": target_id, "TARGET_NAME": "倉庫の軒下の奥（サンプル）", "TARGET_HEIGHT_M": 1.5,
                               "OPENING_ID": opening_id, "NAMED_AREA_ID": "NA-000102", "NOTE": "練習用の対象"},
                "geometry": {"x": _sight_at(15.0, 0.0)[0], "y": _sight_at(15.0, 0.0)[1]}}]
    # A building in two named areas (the main port inside the port), the neighbour next to it.
    links = [{"attributes": {"BUILDING_ID": b, "NAMED_AREA_ID": a, "LINK_KIND": k, "SOURCE": "モック"}}
             for b, a, k in (("BLD-0001", "NA-000102", "所属"), ("BLD-0001", "NA-000101", "所属"), ("BLD-0002", "NA-000102", "隣接"),
                             ("BLD-0003", "NA-000102", "所属"))]
    return {"openings": openings, "targets": targets, "buildings": ledger, "buildings3d": hangar, "areaLinks": links, "changes": changes}

TAXONOMY_ROWS = [
    ("船舶", "大分類,種別,級", "艦名", "", "入港,出港,停泊,航行,荷役"),
    ("船舶 > 貨物船", "", "", "", ""),
    ("船舶 > 貨物船 > コンテナ船", "", "", "", ""),
    ("船舶 > 支援船", "", "", "", ""),
    ("船舶 > 支援船 > 〇〇級", "", "", "△△,□□", ""),
    ("航空機", "大分類,種別,型式", "機番", "", "駐機,離陸,着陸,整備"),
    ("航空機 > 輸送機", "", "", "", ""),
    ("車両", "", "", "", "駐車,移動,集積"),
    ("建物", "", "", "", "工事,完成,解体"),
    ("その他", "", "", "", ""),
]


#: The individuals that say something of themselves: class, name, other names, specifications (JSON), note.
TAXONOMY_MEMBER_ROWS = [
    ("船舶 > 支援船 > 〇〇級", "△△", "AA-101,Sankaku", '{"番号":"101","所属":"第1支援群","拠点":"横須賀","状態":"現役"}', ""),
    ("船舶 > 支援船 > 〇〇級", "□□", "AA-102", '{"番号":"102","拠点":"呉","状態":"改修中"}', "2026 年度まで改修"),
]


def services(files: str, base: str, with_features: bool = True, now: Optional[int] = None) -> dict:
    """The sample services (the format of mock_esri.py --services), with their features when `with_features`."""
    now = now if now is not None else int(time.time() * 1000)
    plans = _created_plans(files) or image_plans(now)
    if with_features:
        _keep_plans(files, plans)
    feats = (lambda items: items) if with_features else (lambda items: [])

    sats, sensors = [], []
    epoch, turn = tle_epoch(now)
    for k, (name, number, series, kind, side, max_ona, swath, raan) in enumerate(SATELLITES):
        l1, l2 = tle(number, epoch, 97.8, 300 + raan + turn, number * 37.0, 14.9)
        sats.append({"attributes": {"SAT_ID": SATELLITE_IDS[name], "SAT_NAME": name, "NORAD_ID": str(number), "TLE_LINE1": l1, "TLE_LINE2": l2, "MAX_OFF_NADIR": max_ona,
                                    "MIN_OFF_NADIR": 15 if kind == "SAR" else 0, "SWATH": swath, "SCENE_LENGTH": swath, "LOOK_SIDE": side,
                                    "SENSOR_TYPE": kind, "SERIES": series, "SCENES_PER_PASS": 3 if kind == "光学" else 1,
                                    "MIN_INTERVAL_MIN": 0, "MAX_PER_DAY": 0, "STATUS": "ACTIVE"}})
    for mode, lo, hi, swath, length, res, primary in (("ストリップマップ", 15, 30, 30, 50, 3.0, 1), ("スポットライト", 15, 30, 5, 5, 1.0, 0),
                                                       ("スキャンSAR", 21, 29, 100, 100, 15.0, 0)):
        sensors.append({"attributes": {"SENSOR": "SAR-Y", "SENSOR_MODE": mode, "MIN_OFF_NADIR": lo, "MAX_OFF_NADIR": hi, "SWATH": swath,
                                       "SCENE_LENGTH": length, "SCENES_PER_PASS": 1, "RESOLUTION_M": res, "IS_DEFAULT": primary}})

    first = plans[0]
    observations = []
    obj_ids = {}
    for ship in first["ships"][:2]:
        obj_ids[ship["n"]] = str(uuid.UUID(int=ship["n"] + 1))
        observations.append({"attributes": {
            "OBS_ID": str(uuid.UUID(int=1000 + ship["n"])), "IMAGE_ID": first["id"], "IMAGE_NAME": first["id"] + ".tif",
            "IMAGE_TIME": first["acquired"], "OBJECT_ID": obj_ids[ship["n"]], "OBJECT_NAME": f"船舶-{ship['n'] + 1}",
            "KIND": "船舶 > 貨物船" if ship["n"] == 0 else "船舶 > 支援船", "ACTIVITY": "停泊", "PRESENT": 1, "NOTE": "サンプル",
            "LENGTH_M": ship["length"], "HEADING": round(ship["heading"] % 360, 1), "CONFIDENCE": "推定", "OBSERVER": "モック",
            "CREATED_AT": first["acquired"] + 5 * HOUR, "UPDATED_AT": first["acquired"] + 5 * HOUR, "PROJECT": "A"},
            "geometry": {"x": round(ship["lon"], 7), "y": round(ship["lat"], 7)}})

    # Name, reading, other names (comma-separated), lon, lat.
    places = [("横須賀港", "よこすかこう", "横須賀本港", 139.672, 35.284), ("東京港", "とうきょうこう", "", 139.790, 35.620),
              ("千葉港", "ちばこう", "", 140.080, 35.580), ("木更津港", "きさらづこう", "", 139.890, 35.375),
              ("羽田空港", "はねだくうこう", "東京国際空港,HND", 139.781, 35.549), ("浦賀水道", "うらがすいどう", "", 139.750, 35.230)]
    requests = []
    for k, (name, cat, achieve, lon, lat, priority, kind, group) in enumerate([
            ("横須賀 定点", "定点", "毎回", 139.672, 35.284, 120, "光学", "第1班"),
            ("木更津 臨時", "臨時", "期間内1回", 139.890, 35.375, 450, "任意", "第2班"),
            ("浦賀水道 夜間", "定点", "毎回", 139.750, 35.230, 700, "SAR", None)]):
        d = 0.02
        requests.append({"attributes": {
            "REQ_ID": str(uuid.UUID(int=5000 + k)), "REQ_NAME": name, "MANAGEMENT_NO": f"M-{k + 1:04d}", "REQUEST_GROUP": group,
            "TEAM_ID": TEAM_IDS.get(group),
            "IDENTIFICATION_NO": f"{20261100 + k + 1}", "CATEGORY": cat, "ACHIEVE": achieve, "START_AT": _day_start(now) - 2 * DAY,
            "END_AT": _day_start(now) + 14 * DAY, "REPEAT": "毎日" if cat == "定点" else "", "STATUS": "有効", "PRIORITY": priority, "BOOST": 0,
            "KIND": kind, "SERIES": "", "LOOK_SIDE": "任意", "ORBIT_DIR": "任意", "TIME_OF_DAY": "夜" if kind == "SAR" else "任意",
            "CLOUD_NO_GO": 60 if kind == "光学" else None, "SHAPE_KIND": "範囲", "REQUESTER": "モック", "CREATED_AT": now - 3 * DAY, "UPDATED_AT": now - 3 * DAY},
            "geometry": {"rings": [_box_ring((lon - d, lat - d, lon + d, lat + d))]}})

    taxonomy = [{"attributes": {"PATH": p, "LEVELS": lv, "NAME_LABEL": nl, "MEMBERS": m, "SPECS": "", "PHOTOS": "", "ACTIVITIES": act, "SORT_ORDER": i}}
                for i, (p, lv, nl, m, act) in enumerate(TAXONOMY_ROWS)]
    members = [{"attributes": {"MEMBER_ID": str(uuid.UUID(int=9000 + i)), "CLASS_PATH": p, "MEMBER_NAME": n, "ALIASES": a, "SPECS": sp, "PHOTOS": "",
                               "NOTE": note, "SORT_ORDER": i}} for i, (p, n, a, sp, note) in enumerate(TAXONOMY_MEMBER_ROWS)]

    sight = sight_features(now)
    out = {"services": [
        {"name": "Catalog", "layers": [{
            "id": 0, "name": "画像カタログ", "geometryType": "polygon", "maxRecordCount": 1000,
            "fields": {"IMG_ID": S, "ACQ_TIME": T, "REG_TIME": T, "SYS_TIME": T, "SENSOR_NAME": S, "OFF_NADIR": D, "SAT_AZIMUTH": D,
                       "CLOUD": D, "STATUS": S, "NOTE": S, "FILE_PATH": {"type": S, "length": 1000}, "COG_URL": {"type": S, "length": 1000},
                       **LEVEL},
            "features": feats([catalog_feature(p, files, base) for p in plans])}]},
        {"name": "Satellites", "layers": [
            {"id": 0, "name": "衛星", "fields": {"SAT_ID": S, "SAT_NAME": S, "NORAD_ID": S, "TLE_LINE1": S, "TLE_LINE2": S, "MAX_OFF_NADIR": D, "MIN_OFF_NADIR": D,
                                                "SWATH": D, "SCENE_LENGTH": D, "LOOK_SIDE": S, "SENSOR_TYPE": S, "SERIES": S, "SCENES_PER_PASS": I,
                                                "MIN_INTERVAL_MIN": D, "MAX_PER_DAY": I, "STATUS": S, **LEVEL},
             "features": feats(sats)},
            {"id": 1, "name": "センサーモード", "fields": {"SENSOR": S, "SENSOR_MODE": S, "MIN_OFF_NADIR": D, "MAX_OFF_NADIR": D, "SWATH": D,
                                                       "SCENE_LENGTH": D, "SCENES_PER_PASS": I, "RESOLUTION_M": D, "IS_DEFAULT": F},
             "features": feats(sensors)},
            {"id": 2, "name": "衛星名の対応表", "fields": {"SAT_NAME": S, "SAT_ID": S, "ALIAS": {"type": S, "length": 1000}, "SENSOR_TYPE": S},
             "features": feats([{"attributes": {"SAT_NAME": n, "SAT_ID": SATELLITE_IDS[n], "ALIAS": a, "SENSOR_TYPE": None}} for n, a in SATELLITE_ALIASES])},
            # 衛星の障害情報 (core/plan/outages.py; empty: entered in the practice, and by the dashboards' 入力).
            {"id": 3, "name": "衛星の障害情報", "fields": {
                "OUTAGE_ID": S, "SAT_NAME": S, "SAT_ID": S, "SENSOR": S, "SENSOR_MODE": S, "OUTAGE_REASON": S, "START_TIME": T, "EXPECTED_END": T,
                "RECOVERED_AT": T, "STOP_IMAGING": F, "NO_ASC_RIGHT": F, "NO_ASC_LEFT": F, "NO_DESC_RIGHT": F, "NO_DESC_LEFT": F,
                "LIMIT_OFF_NADIR": D, "LIMIT_PER_DAY": I, "LIMIT_SCENES_PER_PASS": I, "LIMIT_INTERVAL_MIN": D, "NO_NIGHT": F,
                "OTHER_IMPACT": S, "NOTE": {"type": S, "length": 1000}, "SYSTEM_NAME": S, "LIMIT_ORDERS_PER_DAY": I,
                "LIMIT_SCENES_PER_DAY": I},
             "features": []},
            # 地上局・下ろせる衛星とシステム・処理の工程 (core/plan/stations.py): the 登録見込み of the practice's passes.
            {"id": 4, "name": "地上局", "geometryType": "point", "fields": {"STATION_ID": S, "STATION_NAME": S, "OPERATOR_NAME": S,
                                                                      "MIN_ELEVATION": D, "NOTE": S},
             "features": feats([{"attributes": {"STATION_ID": i, "STATION_NAME": n, "OPERATOR_NAME": "モック", "MIN_ELEVATION": low, "NOTE": None},
                                 "geometry": {"x": x, "y": y}} for i, n, x, y, low in GROUND_STATIONS])},
            {"id": 5, "name": "地上局の紐付け", "fields": {"LINK_ID": S, "STATION_ID": S, "SAT_ID": S, "SYSTEM_NAME": S, "RECEIVE_MIN": D,
                                                        "WAIT_MIN": D, "WAIT_LONG_MIN": D, "NOTE": S},
             "features": feats([{"attributes": {"LINK_ID": str(uuid.UUID(int=9500 + i)), "STATION_ID": g, "SAT_ID": s, "SYSTEM_NAME": y,
                                                "RECEIVE_MIN": r, "WAIT_MIN": None, "WAIT_LONG_MIN": None, "NOTE": None}}
                                for i, (g, s, y, r) in enumerate(STATION_LINKS)])},
            {"id": 6, "name": "処理の工程", "fields": {"STEP_ID": S, "STEP_NAME": S, "STEP_ORDER": I, "SAT_ID": S, "SYSTEM_NAME": S, "STATION_ID": S,
                                                    "SENSOR_TYPE": S, "TYPICAL_MIN": D, "LONG_MIN": D, "TIME_FROM": S, "TIME_TO": S,
                                                    "WEEKDAYS_ONLY": F, "SOURCE": S, "NOTE": S},
             "features": feats([{"attributes": {"STEP_ID": f"STEP-{i + 1:06d}", "STEP_NAME": n, "STEP_ORDER": o, "SAT_ID": None, "SYSTEM_NAME": None,
                                                "STATION_ID": None, "SENSOR_TYPE": k, "TYPICAL_MIN": t, "LONG_MIN": m, "TIME_FROM": a, "TIME_TO": b,
                                                "WEEKDAYS_ONLY": 0, "SOURCE": "サンプルの値", "NOTE": None}}
                                for i, (n, o, k, t, m, a, b) in enumerate(PROCESS_STEPS)])}]},
        {"name": "Observations", "layers": [
            {"id": 0, "name": "観測記録", "geometryType": "point", "fields": OBSERVATION_FIELDS, "attributeRules": OBSERVATION_RULES,
             "features": feats(observations)},
            {"id": 1, "name": "分類体系", "fields": TAXONOMY_FIELDS, "features": feats(taxonomy)},
            {"id": 2, "name": "不可範囲・誤検出", "geometryType": "polygon", "fields": AREA_FIELDS, "features": []},
            {"id": 3, "name": "分類の既知の個体", "fields": TAXONOMY_MEMBER_FIELDS, "features": feats(members)},
            {"id": 4, "name": "観測記録の可動部", "fields": OBS_PART_FIELDS, "features": []},
            {"id": 5, "name": "観測記録の確認", "fields": OBS_REVIEW_FIELDS, "features": []}]},
        {"name": "AI", "layers": [{
            "id": 0, "name": "外部AI結果", "geometryType": "polygon",
            "fields": {"DET_ID": {"type": S, "length": 128}, "IMAGE_ID": S, "CLASS": S, "SCORE": D, "MODEL": S, "DETECTED_AT": T,
                       "LENGTH_M": D, "WIDTH_M": D, "HEADING": D, "STATUS": S},
            "features": feats([f for p in plans for f in ai_features(p)])}]},
        {"name": "Detections", "layers": [{
            "id": 0, "name": "検出結果（転記先）", "geometryType": "polygon",
            "fields": {"IMAGE_ID": S, "FILE_NAME": S, "ACQ_TIME": T, "DETECTED_AT": T, "REGISTERED_AT": T, "CLASS": S, "CLASS_ID": I,
                       "CONFIDENCE": D, "MODEL": S, "STATUS": S, "LON": D, "LAT": D, "AREA_M2": D, "LENGTH_M": D, "WIDTH_M": D, "HEADING": D,
                       "REMARKS": {"type": S, "length": 4000}, "SOURCE": S},
            "features": []}]},
        {"name": "Places", "layers": [{"id": 0, "name": "地名", "geometryType": "point",
                                       "fields": {"NAME": S, "NAME_KANA": {"type": S, "alias": "読み"}, "ALIAS": {"type": S, "alias": "別名"}},
                                       "features": feats([{"attributes": {"NAME": n, "NAME_KANA": k, "ALIAS": a or None}, "geometry": {"x": x, "y": y}}
                                                          for n, k, a, x, y in places])}]},
        {"name": "Requests", "layers": [
            {"id": 0, "name": "撮像依頼台帳", "geometryType": "polygon", "fields": REQUEST_FIELDS, "features": feats(requests)},
            {"id": 1, "name": "出力履歴", "geometryType": "polygon", "fields": HISTORY_FIELDS, "features": []},
            {"id": 2, "name": "チーム", "fields": GROUP_FIELDS, "attributeRules": GROUP_RULES, "features": feats([
                {"attributes": {**a, "TEAM_ID": TEAM_IDS[a["GROUP_NAME"]]}} for a in (
                # 第1班 double-checks its records (観測記録の二重確認, 2026-12-07): the practice shows the 確認待ち.
                {"GROUP_NAME": "第1班", "MEMBERS": f"{_user()}, yamada", "SORT_ORDER": 1, "ACTIVE": 1, "NOTE": "港湾の定点", "DOUBLE_CHECK": 1},
                {"GROUP_NAME": "第2班", "MEMBERS": "sato", "SORT_ORDER": 2, "ACTIVE": 1, "NOTE": "臨時の依頼"},
                {"GROUP_NAME": "旧体制", "MEMBERS": "", "SORT_ORDER": 9, "ACTIVE": 0, "NOTE": "使用停止（古い依頼のため残す）"})])},
            {"id": 3, "name": "撮像の範囲", "geometryType": "polygon", "fields": SHOT_FIELDS, "features": []},
            {"id": 4, "name": "依頼の範囲の変更記録", "geometryType": "polygon", "fields": AREA_CHANGE_FIELDS, "features": []},
            {"id": 5, "name": "撮像依頼の承認の記録", "fields": APPROVAL_FIELDS, "features": []},
            # 年間撮像上限: SAR-Y のスポットライト（4 月から）は第1班・第2班に配分、ストリップマップは配分なし、OPT-X1 は数えるだけ.
            {"id": 6, "name": "年間撮像上限", "fields": QUOTA_FIELDS, "features": feats([{"attributes": a} for a in (
                {"QUOTA_ID": "QUOTA-000001", "SENSOR": "SAR-Y", "SENSOR_MODE": "スポットライト", "ANNUAL_LIMIT": 400, "YEAR_START_MONTH": 4, "NOTE": "契約 A-1"},
                {"QUOTA_ID": "QUOTA-000002", "SENSOR": "SAR-Y", "SENSOR_MODE": "ストリップマップ", "ANNUAL_LIMIT": 300, "YEAR_START_MONTH": 1},
                {"QUOTA_ID": "QUOTA-000003", "SENSOR": "OPT-X1", "YEAR_START_MONTH": 1, "NOTE": "上限なし（数えるだけ）"})])},
            {"id": 7, "name": "チームの配分", "fields": QUOTA_SHARE_FIELDS, "features": feats([{"attributes": {
                "SENSOR": "SAR-Y", "SENSOR_MODE": "スポットライト", "QUOTA_ID": "QUOTA-000001", "YEAR_START": _year_start(now, 4), "REQUEST_GROUP": team,
                "TEAM_ID": TEAM_IDS[team], "SHARE_SCENES": n}}
                for team, n in (("第1班", 150), ("第2班", 150))])},
            {"id": 8, "name": "配分の記録", "fields": QUOTA_LOG_FIELDS, "features": []}]},
        {"name": "Alerts", "layers": [
            {"id": 0, "name": "通報条件", "fields": ALERT_RULE_FIELDS, "features": feats([{"attributes": r} for r in ALERT_RULES])},
            {"id": 1, "name": "ジオフェンス", "geometryType": "polygon", "fields": {"GEOFENCE_ID": CODE, "NAME": S, "ACTIVE": F, "WEIGHT": D, "NAME_EN": S},
             "features": feats([{"attributes": {"GEOFENCE_ID": "GF-000001", "NAME": "横須賀", "ACTIVE": 1, "WEIGHT": 1.0, "NAME_EN": "Yokosuka"},
                                 "geometry": {"rings": [_box_ring(AREA)]}}])},
            {"id": 2, "name": "通報記録", "fields": ALERT_LOG_FIELDS, "features": []},
            {"id": 3, "name": "地名", "geometryType": "polygon", "fields": NAMED_AREA_FIELDS, "attributeRules": NAMED_AREA_RULES,
             "features": feats([{"attributes": {"NAME": n, "KIND": k, "ACTIVE": 1, "NAME_EN": ne, "KIND_EN": ke, "NAMED_AREA_ID": i,
                                                **_owned(NAMED_AREA_EXTRA.get(n, {}))},
                                 "geometry": {"rings": [_box_ring(b)]}} for n, k, b, ne, ke, i in NAMED_AREAS]
                               + [{"attributes": {"NAME": n, "ACTIVE": 1, **_owned(extra)}, "geometry": {"rings": [_box_ring(b)]}}
                                  for n, b, extra in ORG_AREAS])},
            {"id": 4, "name": "国", "geometryType": "polygon",
             "fields": {"COUNTRY_CODE": S, "COUNTRY_NAME": S, "COUNTRY_NAME_EN": S, "ACTIVE": F},
             "features": feats([{"attributes": {"COUNTRY_CODE": c, "COUNTRY_NAME": n, "COUNTRY_NAME_EN": ne, "ACTIVE": 1},
                                 "geometry": {"rings": [_box_ring(b)]}} for c, n, ne, b in COUNTRIES])},
            {"id": 5, "name": "地域のカテゴリー", "fields": AREA_CATEGORY_FIELDS,
             "features": feats([{"attributes": {"CATEGORY_ID": i, "CATEGORY_NAME": n, "CATEGORY_NAME_EN": ne, "PARENT_ID": p or None,
                                                "SORT_ORDER": o, "COLOR": c, "ACTIVE": 1}} for i, n, ne, p, o, c in AREA_CATEGORIES])},
            {"id": 6, "name": "管理番号リスト", "fields": AREA_LIST_FIELDS, "features": feats(_area_lists()[0])},
            {"id": 7, "name": "管理番号リストの中身", "fields": AREA_LIST_ITEM_FIELDS, "features": feats(_area_lists()[1])}]},
        {"name": "Work", "layers": [
            {"id": 0, "name": "分担", "fields": ASSIGNMENT_FIELDS, "features": []},
            {"id": 1, "name": "引き継ぎメモ", "fields": HANDOVER_FIELDS, "features": []},
            {"id": 2, "name": "画像の評価", "geometryType": "polygon", "fields": REVIEW_FIELDS, "features": []},
            {"id": 3, "name": "判読済み", "fields": DONE_FIELDS, "features": []}]},
        {"name": "Events", "layers": [
            {"id": 0, "name": "イベント", "geometryType": "polygon", "fields": EVENT_FIELDS,
             "features": feats([{"attributes": {"EVENT_ID": str(uuid.UUID(int=9000)), "EVENT_NAME": "東京湾 船舶事故（サンプル）", "EVENT_KIND": "事故",
                                                "STATUS": "対応中", "START_AT": now - 2 * DAY, "NOTE": "モックのイベント。画像・記録は「イベントに追加」で"},
                                 "geometry": {"rings": [_box_ring(AREA)]}}])},
            {"id": 1, "name": "イベントの紐付け", "fields": EVENT_LINK_FIELDS, "features": []},
            {"id": 2, "name": "参考情報", "geometryType": "point", "fields": REFERENCE_FIELDS,
             "features": feats([{"attributes": {"INFO_ID": "REF-SAMPLE-0001", "TITLE": "東京湾で船舶の座礁（サンプル）", "INFO_TIME": now - 2 * DAY,
                                                "PUBLISHED_AT": now - 2 * DAY + 3_600_000, "SOURCE": "サンプル海上保安部",
                                                "SOURCE_REF": "航行警報 第1号（モック）", "RELIABILITY": "推定",
                                                "SUMMARY": "モックの参考情報。湾の中ほどで貨物船が座礁、付近を航行する船に注意を呼びかけ",
                                                "KIND": "船舶", "NOTE": "練習用"},
                                 "geometry": {"x": (AREA[0] + AREA[2]) / 2, "y": (AREA[1] + AREA[3]) / 2}}])},
            {"id": 3, "name": "参考情報の紐付け", "fields": REFERENCE_LINK_FIELDS, "features": []}]},
        {"name": "Interests", "layers": [
            {"id": 0, "name": "関心地点", "geometryType": "point", "fields": INTEREST_FIELDS,
             "features": feats([{"attributes": {"INTEREST_ID": str(uuid.UUID(int=9100)), "INTEREST_NAME": "サンプルの岸壁", "OWNER_USER": _user(),
                                                "COLOR": "#1d4ed8", "NOTE": "モックの関心地点"},
                                 "geometry": {"x": (AREA[0] + AREA[2]) / 2, "y": (AREA[1] + AREA[3]) / 2}}])},
            {"id": 1, "name": "関心地域", "geometryType": "polygon", "fields": INTEREST_FIELDS, "features": []}]},
        {"name": "Sight", "layers": [
            {"id": 0, "name": "開口部", "geometryType": "polyline", "fields": SIGHT_OPENING_FIELDS, "features": feats(sight["openings"])},
            {"id": 1, "name": "見通しの対象", "geometryType": "point", "fields": SIGHT_TARGET_FIELDS, "features": feats(sight["targets"])},
            {"id": 2, "name": "建物台帳", "geometryType": "polygon", "fields": BUILDING_FIELDS, "features": feats(sight["buildings"])},
            {"id": 3, "name": "建物の 3D", "geometryType": "multipatch", "fields": BUILDING3D_FIELDS, "features": feats(sight["buildings3d"])},
            {"id": 4, "name": "建物と地名の紐付け", "fields": AREA_LINK_FIELDS, "features": feats(sight["areaLinks"])},
            {"id": 5, "name": "建物の変更記録", "geometryType": "polygon", "fields": BUILDING_CHANGE_FIELDS, "features": feats(sight["changes"])}]},
        {"name": "Organizations", "layers": [
            {"id": 0, "name": "組織台帳", "fields": ORG_FIELDS, "features": feats([
                {"attributes": {"ORG_ID": i, "ORG_NAME": n, "ORG_NAME_EN": ne, "NAME_KANA": k, "NAME_ALIAS": a or None, "PARENT_ID": p or None,
                                "ORG_KIND": kind, "COUNTRY_CODE": c, "ACTIVE": 1, "SORT_ORDER": o, "NOTE": note or None}}
                for i, n, ne, k, a, p, kind, c, o, note in ORGANIZATIONS])},
            {"id": 1, "name": "組織の紐付け", "fields": ORG_LINK_FIELDS, "features": feats(org_links(now))}]},
        {"name": "Dashboards", "layers": [
            {"id": 0, "name": "ダッシュボード", "fields": DASHBOARD_FIELDS, "features": []},
            {"id": 1, "name": "ダッシュボードのコメント", "fields": DASHBOARD_COMMENT_FIELDS, "features": []},
            {"id": 2, "name": "ダッシュボードの変更履歴", "fields": DASHBOARD_REVISION_FIELDS, "features": []},
            {"id": 3, "name": "ダッシュボードの共通の指標", "fields": DASHBOARD_METRIC_FIELDS, "features": []},
            {"id": 4, "name": "ダッシュボードの編集中の人", "fields": DASHBOARD_EDITING_FIELDS, "features": []}]},
        {"name": "Tickets", "layers": ticket_layers(_user(), with_features)},
        {"name": "Notices", "layers": [{"id": 0, "name": "通知", "fields": NOTICE_FIELDS, "features": []}]},
        {"name": "Usage", "layers": [{"id": 0, "name": "機能の使われ方", "fields": FEATURE_USE_FIELDS, "features": []}]},
        {"name": "Glossary", "layers": [{"id": 0, "name": "備考の単語集", "fields": GLOSSARY_FIELDS, "features": feats([
            {"attributes": {"TERM": t, "VARIANTS": v, "READING": r, "ROOT_KIND": k, "DESCRIPTION": d, "SORT_ORDER": o}}
            for t, v, r, k, d, o in GLOSSARY_ROWS])}]},
    ]}
    for service in out["services"]:
        for layer in service["layers"]:
            if (service["name"], layer["id"]) not in NO_EDIT_FIELDS:
                layer["fields"] = {**layer["fields"], **EDIT_FIELDS}
    return out


def add_new_image(store, files: str, base: str) -> str:
    """Registers a new image (acquired an hour ago, registered now) with its AI results; its id."""
    now = int(time.time() * 1000)
    plans = _created_plans(files)
    k = len(plans)
    sat = SATELLITES[k % len(SATELLITES)]
    plan = _image_plan(k, sat[0], now - HOUR, sat[3] == "SAR")
    plan["registered"] = now
    write_image(files, plan)
    _keep_plans(files, plans + [plan])
    store.add(store.layer("Catalog", 0), catalog_feature(plan, files, base))
    for f in ai_features(plan):
        store.add(store.layer("AI", 0), f)
    return plan["id"]


# --- the settings file ------------------------------------------------------------------------------------


#: The mock portal's Web Map (mock_esri.py only, not 練習モード): the dashboards' 重ねるレイヤー read it and its layers (one of
#: them in no settings file: MIKAGE lets the page read it because the map names it; one the settings' 地名; one not a feature layer).
WEB_MAP_ID = "6d1c0f3e2b8a4c7e9f0a1b2c3d4e5f60"


def web_map_services() -> dict:
    """The service only the mock portal's Web Map names (mock_esri.py --services format): 港湾施設 (points) and 港の区域."""
    facilities = [("第1岸壁", "岸壁", 139.735, 35.290), ("第2岸壁", "岸壁", 139.748, 35.296), ("観音埼灯台", "灯台", 139.765, 35.312),
                  ("給油桟橋", "給油", 139.728, 35.305)]

    def box(w: float, s: float, e: float, n: float) -> dict:
        return {"rings": [[[w, s], [w, n], [e, n], [e, s], [w, s]]]}

    zones = [("第1区", 1, box(139.725, 35.282, 139.745, 35.300)), ("第2区", 1, box(139.750, 35.300, 139.775, 35.325)),
             ("旧区域", 0, box(139.700, 35.260, 139.720, 35.275))]
    return {"services": [{"name": "Harbor", "layers": [
        {"id": 0, "name": "港湾施設", "geometryType": "point", "fields": {"NAME": S, "KIND": S},
         "features": [{"attributes": {"NAME": n, "KIND": k}, "geometry": {"x": x, "y": y}} for n, k, x, y in facilities]},
        {"id": 1, "name": "港の区域", "geometryType": "polygon", "fields": {"NAME": S, "ACTIVE": I},
         "features": [{"attributes": {"NAME": n, "ACTIVE": a}, "geometry": g} for n, a, g in zones]}]}]}


def web_maps(base: str) -> dict:
    """The mock portal's Web Map items: id → {"item": its information, "data": the map's JSON (version 2.x)}."""
    rest = f"{base}/arcgis/rest/services"

    def sms(rgba: list) -> dict:
        return {"type": "esriSMS", "style": "esriSMSCircle", "color": rgba, "size": 8, "outline": {"color": [255, 255, 255, 255], "width": 1}}

    data = {
        "operationalLayers": [
            {"id": "facilities", "title": "港湾施設", "url": f"{rest}/Harbor/FeatureServer/0", "layerType": "ArcGISFeatureLayer",
             "visibility": True, "opacity": 1, "popupInfo": {"title": "{NAME}"},
             "layerDefinition": {"drawingInfo": {"renderer": {"type": "uniqueValue", "field1": "KIND", "uniqueValueInfos": [
                 {"value": "岸壁", "label": "岸壁", "symbol": sms([37, 99, 235, 255])},
                 {"value": "灯台", "label": "灯台", "symbol": sms([234, 88, 12, 255])}],
                 "defaultSymbol": sms([107, 114, 128, 255]), "defaultLabel": "そのほか"}}}},
            {"id": "zones-group", "title": "区域", "layerType": "GroupLayer", "visibility": True, "layers": [
                {"id": "zones", "title": "港の区域", "url": f"{rest}/Harbor/FeatureServer/1", "layerType": "ArcGISFeatureLayer",
                 "visibility": True, "opacity": 0.8,
                 "layerDefinition": {"definitionExpression": "ACTIVE = 1", "drawingInfo": {"renderer": {"type": "simple", "symbol": {
                     "type": "esriSFS", "style": "esriSFSSolid", "color": [22, 163, 74, 90],
                     "outline": {"type": "esriSLS", "style": "esriSLSSolid", "color": [22, 163, 74, 255], "width": 1.5}}}}}}]},
            {"id": "places", "title": "地名", "url": f"{rest}/Places/FeatureServer/0", "layerType": "ArcGISFeatureLayer", "visibility": False,
             "layerDefinition": {"drawingInfo": {"renderer": {"type": "simple", "symbol": sms([124, 58, 237, 255])}}}},
            {"id": "hillshade", "title": "陰影起伏", "url": f"{rest}/Hillshade/MapServer", "layerType": "ArcGISTiledMapServiceLayer",
             "visibility": True, "opacity": 0.5},
        ],
        "baseMap": {"title": "OpenStreetMap", "baseMapLayers": [{"id": "osm", "title": "OpenStreetMap", "layerType": "OpenStreetMap"}]},
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
        "version": "2.31",
    }
    item = {"id": WEB_MAP_ID, "title": "港の施設と区域（サンプル）", "type": "Web Map", "owner": "mikage",
            "snippet": "重ねるレイヤーの確認用（模擬サーバーのポータル）", "typeKeywords": ["Web Map", "Map", "Online Map"]}
    return {WEB_MAP_ID: {"item": item, "data": data}}


def write_config(path: str, base: str, files: str, daily: bool = False) -> None:
    """
    A settings file (JSONC) whose services are the mock's (scripts/mock_esri/mock_esri.py); `daily`: with
    the mock's web tool 「日次の計算」 as `dailyService` (not 練習モード's: its server has no web tool).
    """
    text = config_text(base, files)
    if daily:
        text = with_daily_service(text, base)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


#: The mock's web tool 「日次の計算」 (core/request/day_sample.register_daily).
DAILY_SERVICE = "MikageDaily"


def with_daily_service(text: str, base: str) -> str:
    """A settings file's text with `dailyService` the mock's web tool (after `requestExports`)."""
    entry = json.dumps({"url": f"{base}/arcgis/rest/services/{DAILY_SERVICE}/GPServer", "use": "server"}, ensure_ascii=False)
    mark = "  ],\n  // 注目の記録の通報"
    if mark not in text:
        raise ValueError("設定ファイルの requestExports の終わりが見つからない")
    return text.replace(mark, f"  ],\n  // 日次の計算の Web ツール（模擬: このサーバーの中で MIKAGE の計算を動かす）\n  \"dailyService\": {entry},\n"
                                    "  // 注目の記録の通報", 1)


#: The optical system's 採否 file as the practice's system would answer (for 「結果ファイルの取り込み」).
RESULT_FILE = """
      "resultFile": { "format": "csv", "encoding": "cp932",
        "columns": [ { "key": "依頼ID", "target": "id" },
                     { "key": "判定", "target": "result", "map": { "○": "採用", "×": "不採用" } },
                     { "key": "理由", "target": "reason" },
                     { "key": "撮像予定", "target": "plannedAt", "format": "%Y/%m/%d %H:%M" } ] },"""
#: The place search on the internet (地理院), left out of the practice's settings.
GSI_GEOCODER = ',\n    { "type": "gsi", "label": "地理院", "url": "https://msearch.gsi.go.jp/address-search/AddressSearch" }'
TRAINING_HEAD = ("// 練習モードの設定ファイル（MIKAGE が練習を始めるたびに書き出す。手で直しても次に上書きされる）\n"
                 "// サービスはすべてこの PC の中の練習用サーバー。本番の URL・フォルダーは入っていない\n")


def training_config(base: str, files: str, folder: str) -> str:
    """
    練習モード's settings file (JSONC): every service the practice server's
    (`base`), every file in the practice folder `folder` (the day's request
    files, the systems' result files, the 通報 file). No production URL, no
    folder outside it, no service on the internet (the 地理院 place search
    left out), no `featureUse` (nothing counted while practising) and no
    `auditLog` (the practice is not audited: the plugin pauses the log while
    practising).
    """
    text = config_text(base, files, label="練習用", alerts=os.path.join(folder, "通報", "alert_{now:%Y%m%d}.txt"))
    text = TRAINING_HEAD + text.split("\n", 2)[2]
    exports = json.dumps(os.path.join(folder, "撮像計画ファイル").replace("\\", "/"), ensure_ascii=False)
    text = text.replace('"system": "MOCK-OPT",', f'"system": "MOCK-OPT", "folder": {exports},' + RESULT_FILE, 1)
    text = text.replace('"system": "MOCK-SAR",', f'"system": "MOCK-SAR", "folder": {exports},', 1)
    text = text.replace(GSI_GEOCODER, "", 1)
    lines = text.split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith('  "featureUse":'))
    del lines[at - 1:at + 1]  # its comment and itself
    return "\n".join(lines)


def config_text(base: str, files: str, label: str = "モック", alerts: Optional[str] = None) -> str:
    """The settings file's text whose services are the server's (`label` begins their names)."""
    rest = f"{base}/arcgis/rest/services"
    alert_file = json.dumps(alerts or os.path.join(files, "alerts", "alert_{now:%Y%m%d}.txt"), ensure_ascii=False)
    text = f"""// mock_esri.py が書き出した設定ファイル（起動のたびに上書き）。プラグインの「設定…」でこのファイルを選ぶ
// サービスはすべて {rest} のモック。手で直すならコピーしてから
{{
  "imageCatalogs": [
    {{ "label": "モック画像カタログ", "url": "{rest}/Catalog/FeatureServer/0",
      "fields": {{ "id": "IMG_ID", "acquired": "ACQ_TIME", "registered": "REG_TIME", "systemRegistered": "SYS_TIME",
                  "sensor": "SENSOR_NAME", "angle": "OFF_NADIR", "azimuth": "SAT_AZIMUTH", "source": ["FILE_PATH", "COG_URL"],
                  "keywords": ["NOTE", "IMG_ID"] }},
      "columns": [{{ "field": "CLOUD", "label": "雲量" }}, {{ "field": "NOTE", "label": "備考" }}],
      "where": "STATUS = 'PUBLISHED'", "angleKind": "offNadir", "orbitHeight": 600 }}
  ],
  "satelliteCatalogs": [
    {{ "label": "モック衛星", "url": "{rest}/Satellites/FeatureServer/0",
      "fields": {{ "name": "SAT_NAME", "id": "NORAD_ID", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2",
                  "maxOffNadir": "MAX_OFF_NADIR", "minOffNadir": "MIN_OFF_NADIR", "swath": "SWATH", "length": "SCENE_LENGTH",
                  "lookSide": "LOOK_SIDE", "kind": "SENSOR_TYPE", "series": "SERIES", "scenesPerPass": "SCENES_PER_PASS",
                  "minInterval": "MIN_INTERVAL_MIN", "maxPerDay": "MAX_PER_DAY", "satId": "SAT_ID" }},
      "swathUnit": "km", "sarPattern": "SAR", "where": "STATUS = 'ACTIVE'" }}
  ],
  "sensorCatalogs": [
    {{ "label": "モック SAR モード", "url": "{rest}/Satellites/FeatureServer/1",
      "fields": {{ "sensor": "SENSOR", "mode": "SENSOR_MODE", "minOffNadir": "MIN_OFF_NADIR", "maxOffNadir": "MAX_OFF_NADIR", "swath": "SWATH",
                  "length": "SCENE_LENGTH", "scenesPerPass": "SCENES_PER_PASS", "resolution": "RESOLUTION_M", "primary": "IS_DEFAULT" }},
      "swathUnit": "km" }}
  ],
  "satelliteAliases": {{ "label": "モック衛星名の対応表", "url": "{rest}/Satellites/FeatureServer/2",
                        "fields": {{ "satellite": "SAT_NAME", "alias": "ALIAS", "kind": "SENSOR_TYPE", "satId": "SAT_ID" }} }},
  "satelliteOutages": "{rest}/Satellites/FeatureServer/3",
  // 閉じたネットワークでも動くよう雲量予報は使わない（使うなら {{ "url": "https://api.open-meteo.com/v1/forecast" }}）
  "cloudForecast": false,
  "groundStations": {{ "url": "{rest}/Satellites/FeatureServer/4", "links": "{rest}/Satellites/FeatureServer/5",
                      "steps": "{rest}/Satellites/FeatureServer/6" }},
  "observationStores": [
    {{ "label": "モック観測記録", "url": "{rest}/Observations/FeatureServer/0",
      "areas": "{rest}/Observations/FeatureServer/2",
      "taxonomyTable": {{ "url": "{rest}/Observations/FeatureServer/1", "members": "{rest}/Observations/FeatureServer/3" }},
      "parts": "{rest}/Observations/FeatureServer/4",
      "reviews": "{rest}/Observations/FeatureServer/5",
      "rerunRulesOnAreaChange": true }}
  ],
  "aiResultSources": [
    {{ "label": "モック外部AI", "url": "{rest}/AI/FeatureServer/0",
      "fields": {{ "imageId": "IMAGE_ID", "id": "DET_ID", "class": "CLASS", "score": "SCORE", "model": "MODEL", "detectedAt": "DETECTED_AT",
                  "length": "LENGTH_M", "width": "WIDTH_M", "heading": "HEADING" }},
      "where": "STATUS <> 'rejected'", "minScore": 0.3, "kinds": {{ "ship": "船舶", "plane": "航空機" }}, "activity": "停泊", "confidence": "推定" }}
  ],
  "detectionOutputs": [
    {{ "label": "モック検出結果DB", "url": "{rest}/Detections/FeatureServer/0",
      "fields": {{ "imageId": "IMAGE_ID", "fileName": "FILE_NAME", "imageTime": "ACQ_TIME", "detectedAt": "DETECTED_AT", "sentAt": "REGISTERED_AT",
                  "class": "CLASS", "classId": "CLASS_ID", "score": "CONFIDENCE", "model": "MODEL", "status": "STATUS", "lon": "LON", "lat": "LAT",
                  "area": "AREA_M2", "length": "LENGTH_M", "width": "WIDTH_M", "angle": "HEADING", "note": "REMARKS" }},
      "constants": {{ "SOURCE": "mock" }} }}
  ],
  "geocoders": [
    {{ "type": "features", "label": "モック地名", "url": "{rest}/Places/FeatureServer/0", "field": ["NAME", "NAME_KANA", "ALIAS"] }},
    {{ "type": "gsi", "label": "地理院", "url": "https://msearch.gsi.go.jp/address-search/AddressSearch" }}
  ],
  // 撮像依頼台帳（docs/imaging-requests.md の既定の属性名）と日次出力のシステム（出力先は確認画面で選ぶ）
  "requestStores": [
    {{ "label": "モック撮像依頼", "url": "{rest}/Requests/FeatureServer/0", "history": "{rest}/Requests/FeatureServer/1",
      "groups": "{rest}/Requests/FeatureServer/2", "shots": "{rest}/Requests/FeatureServer/3",
      "areaChanges": "{rest}/Requests/FeatureServer/4", "approvals": "{rest}/Requests/FeatureServer/5",
      "quotas": "{rest}/Requests/FeatureServer/6", "quotaShares": "{rest}/Requests/FeatureServer/7",
      "quotaShareLog": "{rest}/Requests/FeatureServer/8", "catalog": "モック画像カタログ",
      "fields": {{}} }}
  ],
  "requestExports": [
    {{ "system": "MOCK-OPT", "label": "モック光学システム", "kind": "光学", "series": ["OPT-X"], "limit": {{ "count": 10 }},
      "format": "csv", "encoding": "cp932", "timeZone": "Asia/Tokyo", "dateFormat": "%Y/%m/%d %H:%M",
      "priority": {{ "table": [{{ "max": 200, "value": "High" }}, {{ "max": 600, "value": "Middle" }}, {{ "max": 1000, "value": "Low" }}] }},
      "columns": [{{ "key": "依頼ID", "source": "id" }}, {{ "key": "名称", "source": "name" }}, {{ "key": "衛星", "source": "satellite" }},
                  {{ "key": "開始", "source": "start" }}, {{ "key": "終了", "source": "end" }}, {{ "key": "範囲", "source": "geometry", "geometry": "wkt", "digits": 5 }},
                  {{ "key": "優先度", "source": "priority" }}, {{ "key": "雲量予報", "source": "cloudForecast" }}, {{ "key": "備考", "source": "warnings" }}] }},
    {{ "system": "MOCK-SAR", "label": "モックSARシステム", "kind": "SAR", "series": ["SAR-Y"], "limit": {{ "count": 10, "scenes": 20 }}, "sceneKm": [30, 30],
      "format": "json", "timeZone": "UTC",
      "priority": {{ "linear": {{ "min": 1, "max": 5 }} }},
      "schema": {{ "type": "object", "required": ["tasks"], "properties": {{
        "issuedAt": {{ "type": "string", "format": "date-time", "x-source": "runDate" }},
        "tasks": {{ "type": "array", "x-source": "requests", "items": {{ "type": "object", "required": ["id", "aoi"], "properties": {{
          "id": {{ "type": "string", "x-source": "id" }}, "satellite": {{ "type": "string", "x-source": "satellite" }},
          "start": {{ "type": "string", "format": "date-time", "x-source": "start" }}, "end": {{ "type": "string", "format": "date-time", "x-source": "end" }},
          "aoi": {{ "type": "object", "x-source": "geometry", "x-geometry": "geojson" }}, "priority": {{ "type": "integer", "x-source": "priority" }} }} }} }} }} }} }}
  ],
  // 注目の記録の通報（条件・ジオフェンス・通報記録は Esri。フォーマットは名前付きで複数、default が最初に選ばれる）
  "alertReports": {{
    "rules": "{rest}/Alerts/FeatureServer/0", "geofences": "{rest}/Alerts/FeatureServer/1", "table": "{rest}/Alerts/FeatureServer/2",
    "namedAreas": "{rest}/Alerts/FeatureServer/3", "countries": "{rest}/Alerts/FeatureServer/4",
    "minConfidence": "推定", "default": "速報",
    "formats": [
      {{ "name": "速報", "delimiter": "|", "timeZone": "Asia/Tokyo", "dateFormat": "%m/%d %H:%M",
        "fields": ["imageTime", {{ "source": "kind", "level": 1 }}, "objectTitle", "activity", "confidence",
                   {{ "source": "place", "empty": "（地名なし）" }}, {{ "source": "lat", "digits": 4 }}, {{ "source": "lon", "digits": 4 }}, "area", "rule"],
        "header": "【注目】{{date}} {{count}}件", "footer": "以上", "columns": {{ "KIND": "kind" }} }},
      // 英語・国コード・度分秒（地名がなければ座標）
      {{ "name": "English", "delimiter": "/", "timeZone": "UTC", "dateFormat": "%d%H%MZ %b %y",
        "fields": ["imageTime", "objectName", "confidence.en", {{ "source": "country", "empty": "--" }},
                   {{ "source": "place.en", "fallback": {{ "source": ["lat", "lon"], "format": "{{dd}}{{mm}}{{ss}}{{h}}" }} }},
                   {{ "source": ["lat", "lon"], "format": "dms" }}, {{ "source": "area.en", "omitEmpty": true }}] }},
      {{ "name": "ファイル（タブ区切り）", "delimiter": "\\t", "dateFormat": "%Y-%m-%d %H:%M:%S", "timeZone": "UTC", "clipboard": false,
        "fields": ["id", "imageTime", "kind", "objectName", "activity", "lat", "lon", "note"],
        "file": {{ "path": {alert_file}, "encoding": "cp932", "append": true }} }}
    ]
  }},
  // 分担（画像ごとに誰が担当中か。各自が「この画像を担当」で取る）と引き継ぎメモ（保存先のテーブル）
  "assignments": "{rest}/Work/FeatureServer/0",
  "imageReviews": "{rest}/Work/FeatureServer/2",
  // 判読済み（新着画像の「判読済み」。自分の行だけ読む: 自分の進捗・判読の履歴）
  "imageDone": "{rest}/Work/FeatureServer/3",
  "handover": {{ "table": "{rest}/Work/FeatureServer/1", "hours": 12, "timeZone": "Asia/Tokyo" }},
  // イベント（地震対応など）: イベントのレイヤーと紐付けテーブル
  "events": {{ "layer": "{rest}/Events/FeatureServer/0", "links": "{rest}/Events/FeatureServer/1" }},
  "referenceInfo": {{ "layer": "{rest}/Events/FeatureServer/2", "links": "{rest}/Events/FeatureServer/3" }},
  // 建物台帳（ドック「建物」: 1 棟 1 行。用途は namedAreas のカテゴリー。変更の記録・3D・地名の紐付け・開口部も）
  "buildings": {{ "url": "{rest}/Sight/FeatureServer/2", "changes": "{rest}/Sight/FeatureServer/5",
                 "threeD": "{rest}/Sight/FeatureServer/3", "areaLinks": "{rest}/Sight/FeatureServer/4",
                 "openings": "{rest}/Sight/FeatureServer/0" }},
  // 組織台帳（ドック「組織」: 相手方の部隊・機関・企業。個体・対象物・観測記録・地名・建物・イベント・参考情報に紐付ける）
  "organizations": {{ "url": "{rest}/Organizations/FeatureServer/0", "links": "{rest}/Organizations/FeatureServer/1" }},
  // 見通し（ドック「見通し」: 見たい点の表。建物と開口部は buildings の表）
  "sight": {{ "targets": "{rest}/Sight/FeatureServer/1" }},
  // 共有の関心地域（地名のレイヤーに用途・よみがな・別名・国・カテゴリーなど。ドック「関心地域・地点」の「共有」で全員が編集。種類は kinds から選ぶ。管理番号リストの表も）
  "namedAreas": {{ "url": "{rest}/Alerts/FeatureServer/3", "categories": "{rest}/Alerts/FeatureServer/5",
                  "countries": "{rest}/Alerts/FeatureServer/4",
                  "lists": "{rest}/Alerts/FeatureServer/6", "listItems": "{rest}/Alerts/FeatureServer/7",
                  "kinds": [{{ "name": "海域", "en": "Sea area" }}, {{ "name": "港", "en": "Port" }}, {{ "name": "施設", "en": "Facility" }}, "島"] }},
  // 個人の関心地域・地点（持ち主の列で一人ずつ。新着画像のカードの「写っている地物」のいちばん上に）
  "interests": {{ "points": "{rest}/Interests/FeatureServer/0", "areas": "{rest}/Interests/FeatureServer/1" }},
  // 統合データ分析のダッシュボード（表・グラフ・地図・数値・文字を 1 画面に。リンク http://127.0.0.1:47632/dashboard/<ID> で共有）
  "dashboards": "{rest}/Dashboards/FeatureServer/0",
  // ダッシュボードのコメントと変更履歴（それぞれ、書かなければボタンが出ない）
  "dashboardComments": "{rest}/Dashboards/FeatureServer/1",
  "dashboardRevisions": "{rest}/Dashboards/FeatureServer/2",
  // ダッシュボードの共通の指標（「撮像率」などの定義を 1 つに。書けるのは担当「管理者」の人、使うのは全員）
  "dashboardMetrics": "{rest}/Dashboards/FeatureServer/3",
  // ダッシュボードを編集中の人（書かなければ「…も編集中」が出ない）
  "dashboardEditing": "{rest}/Dashboards/FeatureServer/4",
  // チケット管理（統合データ分析のタブ「チケット」）と、「不具合・要望の連絡」ドックの送り先のプロジェクト
  "tickets": {{ "url": "{rest}/Tickets/FeatureServer/0", "projects": "{rest}/Tickets/FeatureServer/1", "options": "{rest}/Tickets/FeatureServer/2",
               "comments": "{rest}/Tickets/FeatureServer/3", "changes": "{rest}/Tickets/FeatureServer/4", "links": "{rest}/Tickets/FeatureServer/5",
               "watches": "{rest}/Tickets/FeatureServer/6", "works": "{rest}/Tickets/FeatureServer/7", "plans": "{rest}/Tickets/FeatureServer/8",
               "settings": "{rest}/Tickets/FeatureServer/9", "feedbackProject": "TP-FEEDBACK" }},
  // 汎用通知（起票などを、管理者・チーム・開発者グループに知らせる。書かなければ、これまでの通知だけ）
  "notices": "{rest}/Notices/FeatureServer/0",
  // 機能の使われ方（メニュー・ドックのボタンを使った回数を日・担当ごとに。利用者名は入れない）
  "featureUse": "{rest}/Usage/FeatureServer/0",
  // 備考の単語集（観測記録・不可範囲の備考に語の候補を出し、表記ゆれを知らせる）
  "glossary": "{rest}/Glossary/FeatureServer/0",
  // 書き込むレイヤーの作成日時・作成者・更新日時・更新者（既定の属性名。作成者・更新者は環境変数 USERNAME）
  "editTracking": {{ "userVariable": "USERNAME" }}
}}
"""
    return text if label == "モック" else text.replace("モック", label)
