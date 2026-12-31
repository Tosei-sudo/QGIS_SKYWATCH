"""統合データ分析のヘルプの写真に使うデータを、模擬サーバーに追加する（東京湾の 5 か所・撮る日までの 90 日・画像 約 70 枚・観測記録 約 600 件・イベント・撮像依頼・地名）。

    python3 seed.py <模擬サーバーのポート>
"""
import json, random, sys, uuid, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

REST = f"http://127.0.0.1:{sys.argv[1] if len(sys.argv) > 1 else 8790}/arcgis/rest/services"
random.seed(20261220)
UTC = timezone.utc

def edit(layer, adds):
    for i in range(0, len(adds), 200):
        body = urllib.parse.urlencode({"f": "json", "adds": json.dumps(adds[i:i + 200], ensure_ascii=False)}).encode()
        r = json.load(urllib.request.urlopen(f"{REST}/{layer}/applyEdits", body))
        bad = [x for x in r.get("addResults", []) if not x.get("success")]
        if r.get("error") or bad:
            raise SystemExit(f"{layer}: {r}")

ms = lambda d: int(d.timestamp() * 1000)
PLACES = {  # 名前: (中心 x, y, 画像の箱の半分)
    "横須賀": (139.750, 35.300, 0.035), "東京港": (139.800, 35.615, 0.035), "千葉港": (140.060, 35.585, 0.035),
    "木更津": (139.895, 35.375, 0.03), "羽田": (139.785, 35.548, 0.03),
}
SENSORS = [("OPT-X1", "OPTX1", 3, 1, 30), ("OPT-X2", "OPTX2", 4, 1, 42), ("SAR-Y1", "SARY1", 5, 20, 48), ("SAR-Y2", "SARY2", 6, 9, 18)]
END = datetime.now(UTC).replace(hour=23, minute=0, second=0, microsecond=0) - timedelta(days=1)
START = END - timedelta(days=90)

images = []
order = list(PLACES)
k = 0
for sat, short, every, hh, mm in SENSORS:
    d = START + timedelta(days=random.randint(0, every - 1))
    while d < END:
        t = d.replace(hour=hh, minute=mm)
        if t < END:
            place = order[k % len(order)]; k += 1
            cx, cy, r = PLACES[place]
            cloud = round(random.choice([0, 0.02, 0.05, 0.1, 0.2, 0.35, 0.5, 0.7, 0.85]), 2) if sat.startswith("OPT") else 0.0
            images.append(dict(id=f"{short}_{t:%Y%m%d_%H%M}", t=t, sat=sat, place=place, cloud=cloud,
                               box=(cx - r + random.uniform(-0.004, 0.004), cy - r + random.uniform(-0.004, 0.004), 2 * r)))
        d += timedelta(days=every + random.choice([0, 0, 1, -1]))
images.sort(key=lambda i: i["t"])

def ring(x, y, s):
    return [[[x, y], [x, y + s], [x + s, y + s], [x + s, y], [x, y]]]

edit("Catalog/FeatureServer/0", [{"attributes": {
    "IMG_ID": i["id"], "ACQ_TIME": ms(i["t"]), "REG_TIME": ms(i["t"] + timedelta(hours=3)), "SYS_TIME": ms(i["t"] + timedelta(hours=3)),
    "SENSOR_NAME": i["sat"], "OFF_NADIR": round(random.uniform(3, 28), 1), "SAT_AZIMUTH": round(random.uniform(0, 360), 1),
    "CLOUD": i["cloud"], "STATUS": "PUBLISHED", "NOTE": f"{i['place']} 定期観測"},
    "geometry": {"rings": ring(*i["box"])}} for i in images])

# 個体: (場所, 分類の道, 名前, 個体ID, 全長, 幅, 在の割合)
M1, M2 = "00000000-0000-0000-0000-000000002328", "00000000-0000-0000-0000-000000002329"
things = []
def add(place, kind, name, n=1, length=(80, 200), member="", p=0.8, qty=None):
    for j in range(n):
        cx, cy, r = PLACES[place]
        things.append(dict(oid=str(uuid.uuid4()), place=place, kind=kind, name=name if member else f"{place} {name}-{j + 1}" if n > 1 else f"{place} {name}",
                           member=member, len=round(random.uniform(*length)), p=p, qty=qty,
                           x=cx + random.uniform(-r * 0.6, r * 0.6), y=cy + random.uniform(-r * 0.6, r * 0.6), hd=random.uniform(0, 360)))
add("横須賀", "船舶 > 支援船 > 〇〇級", "△△", member=M1, length=(150, 150), p=0.7)
add("横須賀", "船舶 > 支援船 > 〇〇級", "□□", member=M2, length=(150, 150), p=0.55)
add("横須賀", "船舶 > 支援船", "支援船", 3, (60, 110), p=0.75)
add("横須賀", "船舶 > 貨物船", "貨物船", 2, (90, 160), p=0.5)
add("東京港", "船舶 > 貨物船 > コンテナ船", "コンテナ船", 4, (200, 330), p=0.6)
add("東京港", "船舶 > 貨物船", "貨物船", 3, (90, 180), p=0.55)
add("千葉港", "船舶 > 貨物船", "貨物船", 3, (100, 200), p=0.6)
add("千葉港", "車両", "車両の集積", 2, (5, 8), p=0.85, qty=(10, 60))
add("木更津", "船舶 > 支援船", "支援船", 2, (50, 90), p=0.7)
add("木更津", "航空機 > 輸送機", "輸送機", 2, (30, 45), p=0.6)
add("羽田", "航空機 > 輸送機", "輸送機", 4, (35, 70), p=0.75)
add("羽田", "車両", "車両の集積", 1, (5, 8), p=0.9, qty=(5, 30))
ACT = {"船舶": ["停泊", "停泊", "停泊", "入港", "出港", "航行", "荷役"], "航空機": ["駐機", "駐機", "離陸", "着陸", "整備"], "車両": ["駐車", "集積", "移動"]}
WHO = ["suzuki", "suzuki", "sato", "yamada", "tanaka"]
CONF = ["確実", "確実", "推定", "推定", "推定", "可能性"]

obs = []
seen = {}
for im in images:
    for th in things:
        if th["place"] != im["place"]:
            continue
        top = th["kind"].split(" > ")[0]
        a = dict(OBS_ID=str(uuid.uuid4()), IMAGE_ID=im["id"], IMAGE_NAME=f"{im['id']}.tif", IMAGE_TIME=ms(im["t"]), OBJECT_ID=th["oid"],
                 OBJECT_NAME=th["name"], KIND=th["kind"], SATELLITE=im["sat"], OBSERVER=random.choice(WHO), CONFIDENCE=random.choice(CONF),
                 CREATED_AT=ms(im["t"] + timedelta(hours=random.uniform(4, 30))), PROJECT="A")
        a["UPDATED_AT"] = a["CREATED_AT"]
        if th["member"]:
            a["MEMBER_ID"] = th["member"]
        if im["cloud"] >= 0.7 and random.random() < 0.6:
            a.update(PRESENT=0, UNSEEN_REASON="雲")
        elif random.random() < th["p"]:
            a.update(PRESENT=1, ACTIVITY=random.choice(ACT[top]))
            if top != "車両":
                a.update(LENGTH_M=th["len"] + random.randint(-3, 3), HEADING=round((th["hd"] + random.uniform(-25, 25)) % 360, 1))
                if top == "船舶":
                    a["WIDTH_M"] = round(th["len"] / 7, 1)
            else:
                a["QUANTITY"] = random.randint(*th["qty"])
            seen[th["oid"]] = True
        elif seen.get(th["oid"]):
            a.update(PRESENT=0)
        else:
            continue
        x = th["x"] + random.uniform(-0.002, 0.002); y = th["y"] + random.uniform(-0.002, 0.002)
        obs.append({"attributes": a, "geometry": {"x": x, "y": y}})
edit("Observations/FeatureServer/0", obs)

# イベント 2 件・撮像依頼 8 件（状態・チーム・種類を散らす）
now = END
edit("Events/FeatureServer/0", [
    {"attributes": {"EVENT_ID": str(uuid.uuid4()), "EVENT_NAME": "千葉港 大型船の集中入港", "EVENT_KIND": "注目", "STATUS": "対応中",
                    "START_AT": ms(now - timedelta(days=12)), "NOTE": "ダミー"}, "geometry": {"rings": ring(140.02, 35.55, 0.07)}},
    {"attributes": {"EVENT_ID": str(uuid.uuid4()), "EVENT_NAME": "羽田 輸送機の展開", "EVENT_KIND": "訓練", "STATUS": "終了",
                    "START_AT": ms(now - timedelta(days=40)), "END_AT": ms(now - timedelta(days=33)), "NOTE": "ダミー"}, "geometry": {"rings": ring(139.75, 35.52, 0.06)}},
])
reqs = []
for n, (name, grp, cat, st, kind, pr, place) in enumerate([
    ("東京港 コンテナ埠頭", "第1班", "定点", "有効", "光学", 200, "東京港"), ("千葉港 岸壁", "第1班", "定点", "有効", "任意", 300, "千葉港"),
    ("羽田 駐機場", "第2班", "定点", "有効", "SAR", 250, "羽田"), ("木更津 臨時 A", "第2班", "臨時", "申請中", "光学", 400, "木更津"),
    ("横須賀 夜間", "第1班", "定点", "無効", "SAR", 600, "横須賀"), ("東京港 臨時", "第2班", "臨時", "差し戻し", "任意", 500, "東京港"),
    ("千葉港 臨時", "第1班", "臨時", "有効", "光学", 350, "千葉港"), ("羽田 臨時", "第2班", "臨時", "完了", "任意", 450, "羽田")]):
    cx, cy, r = PLACES[place]
    s = now - timedelta(days=random.randint(10, 60))
    reqs.append({"attributes": {"REQ_ID": str(uuid.uuid4()), "REQ_NAME": name, "MANAGEMENT_NO": f"M-{n + 10:04d}", "REQUEST_GROUP": grp,
                 "CATEGORY": cat, "ACHIEVE": "毎回" if cat == "定点" else "期間内1回", "REPEAT": "毎日" if cat == "定点" else "", "STATUS": st,
                 "PRIORITY": pr, "BOOST": 0, "KIND": kind, "START_AT": ms(s), "END_AT": ms(s + timedelta(days=random.randint(30, 90))),
                 "REQUESTER": random.choice(WHO), "CREATED_AT": ms(s - timedelta(days=2)), "UPDATED_AT": ms(s)},
                 "geometry": {"rings": ring(cx - r / 2, cy - r / 2, r)}})
edit("Requests/FeatureServer/0", reqs)
# 共有の関心地域（地名）を 4 つ足す（東京湾の下に）
areas = [("東京港", "港", "Port of Tokyo", "NA-000201", "PORT", "東京港"), ("千葉港", "港", "Port of Chiba", "NA-000301", "PORT", "千葉港"),
         ("木更津港", "港", "Port of Kisarazu", "NA-000401", "PORT", "木更津"), ("羽田空港", "施設", "Haneda Airport", "NA-000501", "AIRPORT", "羽田")]
edit("Alerts/FeatureServer/3", [{"attributes": {"NAME": n, "KIND": k, "ACTIVE": 1, "NAME_EN": en, "KIND_EN": "Port" if k == "港" else "Facility", "NAMED_AREA_ID": i,
      "AREA_USE": "両方", "COUNTRY_CODE": "JP", "CATEGORY_ID": c, "PARENT_ID": "NA-000001", "OWNER_GROUP": "第1班" if n != "羽田空港" else "第2班", "PRIORITY": 300},
      "geometry": {"rings": ring(PLACES[pl][0] - PLACES[pl][2], PLACES[pl][1] - PLACES[pl][2], 2 * PLACES[pl][2])}} for n, k, en, i, c, pl in areas])
print(f"images {len(images)}, observations {len(obs)}, things {len(things)}, requests {len(reqs)}")
