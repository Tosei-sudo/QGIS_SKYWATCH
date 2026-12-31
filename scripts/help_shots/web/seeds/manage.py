"""「データ管理」の写真のデータ: 同じ意味で分かれた分類・活動・個体と、約 3,400 件の観測記録。

    manage.py <模擬サーバーのデータのフォルダ> <サービスのアドレス> [ships | news | check | deleted]

ships: 画像に写る船（記録の付け直し。GDAL のある Python で）、news: 最近登録された項目、check: 食い違いのある行、deleted: 削除された記録。
"""
import json
import random
import sqlite3
import sys
from datetime import datetime, timezone

from common import AREAS, BOARDS, CATALOG, CLASSES, DAY, HOUR, MEMBERS, MINUTE, NOW, RECORDS, REQUESTS, RULES, Server, ago, uid

server = Server(*sys.argv[1:3])
CARGO, BOX = "船舶 > 貨物船", "船舶 > 貨物船 > コンテナ船"
#: 観測記録のひな形（列をそろえる）
FIRST = {k: v for k, v in server.rows(RECORDS)[0].items() if k != "OBJECTID"}


def spec(**values):
    return json.dumps(values, ensure_ascii=False)


def base():
    said = {r["PATH"]: r["OBJECTID"] for r in server.rows(CLASSES)}
    server.update(CLASSES, [{"OBJECTID": said["船舶"], "ACTIVITIES": "入港,入航,出港,停泊,航行,荷役"}, {"OBJECTID": said[CARGO], "SPECS": spec(全長="180", 全幅="30", 別名="ばら積み船")},
                            {"OBJECTID": said[BOX], "SPECS": spec(全長="200", 全幅="32", 別名="コンテナー船")}])
    server.add(CLASSES, [{"PATH": p, "CLASS_ID": uid(n), "SPECS": s, "SORT_ORDER": 90 + n} for p, n, s in (
        ("船舶 > 貨物", 1, spec(全長="150", 別名="カーゴ")), ("船舶 > 貨物 > コンテナ船", 2, ""), ("船舶 > 貨物 > RORO船", 3, ""), ("船舶 > 漁船", 4, ""), ("船舶 > タンカー", 5, ""), ("船舶 > 油槽船", 6, spec(別名="タンカ")),
        ("航空機 > 輸送ヘリコプター", 7, ""), ("航空機 > 輸送ヘリ", 8, ""), ("航空機 > 輸送機 > C-1", 9, ""), ("航空機 > 輸送機 > C1", 10, ""))])
    server.add(MEMBERS, [{"MEMBER_ID": uid(m), "CLASS_PATH": c, "MEMBER_NAME": n, "ALIASES": a, "SPECS": s, "PHOTOS": "", "NOTE": "", "SORT_ORDER": 5} for m, c, n, a, s in (
        (11, "船舶 > 支援船", "ＡＡ－101", "", "{}"), (12, "船舶 > 貨物", "ひかり丸", "", "{}"), (13, CARGO, "ひかり丸", "HIKARI", spec(船籍="日本")))])
    rnd, out = random.Random(5), []

    def many(n, kind, cid, words, name=None, **own):
        for _ in range(n):
            i, day = len(out), rnd.randrange(200)
            at = ago(day + 1, "13:26") - rnd.randrange(80_000_000)
            thing = uid(500_000 + i) if name is None else uid(490_000 + sum(map(ord, str(cid) + name)))
            out.append({"attributes": FIRST | {"OBS_ID": uid(10_000 + i), "IMAGE_ID": f"OLD_{day:04d}", "IMAGE_NAME": f"OLD_{day:04d}.tif", "IMAGE_TIME": at, "KIND": kind, "CLASS_ID": cid, "OBJECT_ID": thing, "OBJECT_NAME": name or kind.split(" > ")[-1],
                                               "LENGTH_M": 120.0, "HEADING": None, "NOTE": "", "CONFIDENCE": "確実", "ACTIVITY": rnd.choice(words), "CREATED_AT": at + 90 * MINUTE, "UPDATED_AT": at + 90 * MINUTE} | own,
                        "geometry": {"x": 139.6 + rnd.random() * 0.4, "y": 35.1 + rnd.random() * 0.4}})
    sea, air = ["入港"] * 5 + ["入航"] * 2 + ["停泊"] * 6 + ["荷役"] * 2, ["駐機"] * 5 + ["離陸", "着陸"]
    many(1180, CARGO, None, sea); many(742, BOX, None, sea); many(214, "船舶 > 貨物", uid(1), sea); many(63, "船舶 > 貨物 > コンテナ船", uid(2), sea); many(41, "船舶 > 貨物 > RORO船", uid(3), sea)
    many(27, "船舶 > 貨物", uid(1), sea, "ひかり丸", MEMBER_ID=uid(12)); many(33, CARGO, None, sea, "ひかり丸", MEMBER_ID=uid(13))
    many(96, "船舶 > 漁船", uid(4), sea); many(310, "船舶 > タンカー", uid(5), sea); many(22, "船舶 > 油槽船", uid(6), sea); many(18, "船舶 > 支援船", None, sea, "ＡＡ－101", MEMBER_ID=uid(11))
    many(52, "船舶 > 支援船 > 〇〇級", None, sea, "△△", MEMBER_ID="00000000-0000-0000-0000-000000002328")
    many(188, "航空機 > 輸送ヘリコプター", uid(7), air); many(35, "航空機 > 輸送ヘリ", uid(8), air); many(120, "航空機 > 輸送機 > C-1", uid(9), air); many(9, "航空機 > 輸送機 > C1", uid(10), air); many(240, "車両", None, ["駐車", "移動"])
    server.add(RECORDS, out)
    server.add(RULES, [{"KIND": "船舶 > 貨物", "ACTIVITIES": w, "MIN_CONFIDENCE": "", "ACTIVE": 1, "NOTE": "貨物の出入り"} for w in ("入航,荷役", "*")])
    server.add(BOARDS, [{"DASHBOARD_ID": f"DM-SAMPLE{i}", "TITLE": t, "OWNER_USER": "sato", "SHARED": 1, "REVISION": 1, "LAYOUT": json.dumps(
        {"format": "mikage-dashboard", "version": 1, "params": [], "data": [{"name": n, "lang": "sql", "text": q, "key": ""}], "links": [], "panels": []}, ensure_ascii=False)} for i, (t, n, q) in enumerate((
            ("貨物の出入り", "貨物の記録", "SELECT * FROM TBL_OBSERVATION WHERE KIND = '船舶 > 貨物'"), ("港の混み具合", "月ごとの隻数", "SELECT COUNT(*) FROM TBL_OBSERVATION WHERE KIND IN ('船舶 > 貨物', '船舶 > タンカー')")))])
    return len(out)


def ships():
    """「記録の付け直し」: 船を描いた 3 枚の画像を画像カタログに追加し、写った船を「船舶 > 貨物船」で記録する。"""
    from ships import draw
    server.update(CLASSES, [{"OBJECTID": r["OBJECTID"], "ACTIVITIES": "入港,入航,出港,停泊,沖待ち,航行,荷役"} for r in server.rows(CLASSES, "PATH = '船舶'")])
    rnd, out, images = random.Random(7), [], draw(f"{server.data}/files/catalog")
    shown = {k: v for k, v in server.rows(CATALOG)[0].items() if k != "OBJECTID"}
    server.add(MEMBERS, [{"MEMBER_ID": uid(21), "CLASS_PATH": CARGO, "MEMBER_NAME": "はやて丸", "ALIASES": "", "SPECS": "{}", "PHOTOS": "", "NOTE": "", "SORT_ORDER": 5}])

    def one(image, at, lon, lat, thing, ship):
        own = {"MEMBER_ID": uid(21), "OBJECT_NAME": "はやて丸"} if thing == 6 else {"OBJECT_NAME": "貨物船"}
        out.append({"attributes": FIRST | {"OBS_ID": uid(900_000 + len(out)), "IMAGE_ID": image, "IMAGE_NAME": image, "IMAGE_TIME": at, "KIND": CARGO, "CLASS_ID": None, "OBJECT_ID": uid(800_000 + thing), "LENGTH_M": float(ship["length"]),
                                           "WIDTH_M": float(ship["width"]), "HEADING": None, "NOTE": "", "CONFIDENCE": "確実", "ACTIVITY": "停泊", "OBSERVER": rnd.choice(["佐藤", "鈴木", "高橋"]), "PRESENT": 1, "CREATED_AT": at + 90 * MINUTE, "UPDATED_AT": at + 90 * MINUTE} | own,
                    "geometry": {"x": lon, "y": lat}})
    n = 0
    for p in images:
        w, s, e, north = p["box"]
        server.add(CATALOG, [{"attributes": shown | {"IMG_ID": p["id"], "ACQ_TIME": p["at"], "REG_TIME": p["at"] + 9_000_000, "SYS_TIME": p["at"] + 9_000_000, "SENSOR_NAME": "OPT-X" + p["id"][4], "NOTE": "東京湾 錨地", "FILE_PATH": p["path"], "COG_URL": None},
                              "geometry": {"rings": [[[w, s], [w, north], [e, north], [e, s], [w, s]]]}}])
        for x in p["ships"]:
            one(p["id"], p["at"], x["lon"], x["lat"], n, x)
            for k in range(rnd.randrange(1, 9)):  # 前の画像の記録（ファイルはない）
                one(f"OLD_{rnd.randrange(200):04d}", p["at"] - (k + 1) * 6 * DAY - rnd.randrange(80_000_000), x["lon"] + rnd.random() * .01, x["lat"], n, x)
            n += 1
    # サンプルの「船舶-1」は画像が粗いので、長さの条件から外す
    server.update(RECORDS, [{"OBJECTID": r["OBJECTID"], "LENGTH_M": 120} for r in server.rows(RECORDS, "OBJECT_NAME = '船舶-1'")])
    server.add(RECORDS, out)


def news():
    """「新しく増えた項目」: 登録者・登録日（サーバーが付ける列）を、じかに SQLite に書く。"""
    c = sqlite3.connect(f"{server.data}/mock.sqlite", timeout=20)
    records, classes, members = "t_Observations_0", "t_Observations_1", "t_Observations_3"
    old = ago(300, "10:00")

    def copy(table, like, **new):
        names = [r[1] for r in c.execute(f'pragma table_info("{table}")') if r[1] != "oid"]
        v = dict(zip(names, c.execute(f"select {','.join(names)} from {table} where {like} limit 1").fetchone())) | new
        c.execute(f"insert into {table} (oid,{','.join(names)}) values ((select max(oid)+1 from {table}),{','.join('?' * len(names))})", [v[n] for n in names])

    def few(where, n, who):
        """記録を新しい方から n 件だけ残し、記録者を付ける。"""
        c.execute(f"delete from {records} where {where} and oid not in (select oid from {records} where {where} order by IMAGE_TIME desc limit ?)", (n,))
        for i, (oid,) in enumerate(c.execute(f"select oid from {records} where {where} order by IMAGE_TIME desc").fetchall()):
            c.execute(f"update {records} set OBSERVER=?, IMAGE_TIME=?, CREATED_AT=? where oid=?", (who[i % len(who)], ago(1, "10:20") - i * 5_000_000, ago(1, "13:00") - i * 5_000_000, oid))

    def new(path, cid, user, at):
        if not c.execute(f"select 1 from {classes} where PATH=?", (path,)).fetchone():
            copy(classes, "PATH='船舶 > 漁船'", PATH=path, CLASS_ID=cid, SORT_ORDER=95)
        c.execute(f"update {classes} set CREATED_DATE=?, CREATED_USER=? where PATH=?", (at, user, path))

    def record(n, kind, cid, who, day, activity=None, **more):
        for j in range(n):
            at = ago(day, "10:10") - j * 40_000_000
            copy(records, "KIND='船舶 > 漁船'", **{"OBS_ID": uid(800_000 + c.execute(f"select count(*) from {records}").fetchone()[0]), "OBJECT_ID": uid(900_000 + sum(map(ord, kind)) * 100 + j), "OBJECT_NAME": kind.split(" > ")[-1], "KIND": kind, "CLASS_ID": cid,
                                                    "ACTIVITY": activity, "IMAGE_TIME": at, "CREATED_AT": at + 90 * MINUTE, "OBSERVER": who} | more)

    for t in (classes, members):
        c.execute(f"update {t} set CREATED_DATE=?, CREATED_USER='suzuki'", (old,))
    c.execute(f"update {records} set CREATED_AT=IMAGE_TIME+5400000, OBSERVER='鈴木'")
    for i, (path, n) in enumerate((("船舶 > 護衛艦", 691), ("船舶 > 客船", 142), ("船舶 > フェリー", 88), ("車両 > クレーン車", 64), ("車両 > トラック", 210))):
        copy(classes, "PATH='船舶 > 漁船'", PATH=path, CLASS_ID=uid(60 + i), SORT_ORDER=60 + i, ACTIVITIES="")
        for j in range(n):
            at = ago(1, "11:00") - (j % 180) * DAY - 1_000_000 * i
            copy(records, "KIND='船舶 > 漁船'", OBS_ID=uid(700_000 + i * 1000 + j), OBJECT_ID=uid(710_000 + i * 1000 + j), OBJECT_NAME=path.split(" > ")[-1], KIND=path, CLASS_ID=uid(60 + i),
                 ACTIVITY=("停泊", "航行", "入港", "出港", "沖待ち")[j % 5] if i < 3 else ("駐車", "移動")[j % 2], IMAGE_TIME=at, CREATED_AT=at + 90 * MINUTE)
    # 新しい分類
    few("KIND='船舶 > 貨物' and MEMBER_ID is null", 11, ["佐藤", "佐藤", "佐藤", "高橋"]); few("KIND='船舶 > 貨物 > コンテナ船'", 2, ["佐藤"]); few("KIND='船舶 > 貨物 > RORO船'", 1, ["佐藤"])
    new("船舶 > 貨物", uid(1), "sato", ago(1, "9:12")); new("船舶 > 貨物 > コンテナ船", uid(2), "sato", old); new("船舶 > 貨物 > RORO船", uid(3), "sato", old)
    c.execute(f"update {records} set CLASS_ID=null, KIND='船舶 > 支援船', MEMBER_ID=null where KIND='船舶 > 貨物' and MEMBER_ID is not null")
    c.execute(f"delete from {members} where MEMBER_NAME='ひかり丸' and CLASS_PATH='船舶 > 貨物'")
    few("KIND='航空機 > 輸送ヘリ'", 12, ["高橋"]); new("航空機 > 輸送ヘリ", uid(8), "takahashi", ago(4, "15:40"))
    new("船舶 > 支援船 > 測量船", uid(71), "ito", ago(7, "11:05")); record(2, "船舶 > 支援船 > 測量船", uid(71), "伊藤", 7, "停泊")
    new("車両 > クレーン", uid(72), "watanabe", ago(13, "14:22")); record(12, "車両 > クレーン", uid(72), "渡辺", 13, "駐車")
    # 新しい個体
    for path, name, n, user, who, day, count in ((CARGO, "第2あさひ丸", 81, "sato", "佐藤", 2, 3), ("船舶 > 護衛艦", "はるかぜ", 82, "ito", "伊藤", 9, 5), (CARGO, "第２あさひ丸", 83, "suzuki", "鈴木", 5, 41)):
        copy(members, "MEMBER_NAME='ＡＡ－101'", MEMBER_ID=uid(n), CLASS_PATH=path, MEMBER_NAME=name, CREATED_DATE=old if n == 83 else ago(day, "16:30"), CREATED_USER=user)
        record(count, path, None if path == CARGO else uid(60), who, day, "入港" if n == 83 else "停泊", MEMBER_ID=uid(n), OBJECT_NAME=name)
    # 手入力の活動「入航」「沖待」
    c.execute(f"update {records} set ACTIVITY='入港' where ACTIVITY='入航'"); c.execute(f"update {classes} set ACTIVITIES='入港,出港,停泊,航行,荷役,沖待ち' where PATH='船舶'")
    record(6, CARGO, None, "鈴木", 1, "入航"); record(9, "船舶 > タンカー", uid(5), "田中", 5, "沖待")
    c.commit()


def check():
    """「データの点検」: 登録のない分類・チームを指す行と、大分類が割れた対象物。"""
    # はじめからある食い違いをなくす: ID のない分類に ID を付け、観測記録に種別の分類 ID を書く
    server.update(CLASSES, [{"OBJECTID": r["OBJECTID"], "CLASS_ID": uid(20 + n)} for n, r in enumerate(server.rows(CLASSES)) if not r["CLASS_ID"]])
    ids, out = {r["PATH"]: r["CLASS_ID"] for r in server.rows(CLASSES)}, []
    server.update(RECORDS, [{"OBJECTID": r["OBJECTID"], "CLASS_ID": ids[r["KIND"]]} for r in server.rows(RECORDS) if r["KIND"] in ids and r["CLASS_ID"] != ids[r["KIND"]]])

    def record(kind, n, cid, name="", thing=""):
        for _ in range(n):
            k = len(out)
            out.append({"attributes": {"OBS_ID": f"chk-{k}", "IMAGE_ID": f"C{k}", "IMAGE_NAME": f"C{k}.tif", "IMAGE_TIME": NOW - k * HOUR, "OBJECT_ID": thing or f"chk-t{k}", "OBJECT_NAME": name or kind.split(" > ")[-1], "KIND": kind, "CLASS_ID": cid,
                                       "PRESENT": 1, "CREATED_AT": NOW, "UPDATED_AT": NOW}, "geometry": {"x": 139.7, "y": 35.3}})
    record("船舶 > 測量船", 43, "C901"); record("船舶 > 調査船", 8, "C902"); record("航空機 > 練習機", 12, "C903"); record("船舶 > 漁船", 26, "C904")
    record("船舶 > 支援船", 3, ids["船舶 > 支援船"], "青いクレーン船", "chk-split"); record("車両", 1, ids["車両"], "青いクレーン船", "chk-split")
    server.add(RECORDS, out)
    server.update(REQUESTS, [{"OBJECTID": r["OBJECTID"], "REQUEST_GROUP": "第4班", "TEAM_ID": "TEAM-000009"} for r in server.rows(REQUESTS)[1:3]])


def deleted():
    """「削除データの復元」: 何人かが削除した記録・不可範囲・誤検出。"""
    out = []

    def gone(hours, by):
        at = NOW - int(hours * HOUR)
        return {"DELETED_AT": at, "UPDATED_AT": at, "UPDATED_DATE": at, "UPDATED_USER": by, "UPDATED_BY": by}

    def record(kind, image, name=None, words="停泊", who="鈴木", **more):
        n = len(out) + 1
        made = taken(image) + 2 * HOUR
        out.append({"attributes": FIRST | {"OBS_ID": uid(990_000 + n), "OBJECT_ID": uid(991_000 + n), "OBJECT_NAME": name or kind.split(" > ")[-1], "KIND": kind, "CLASS_ID": None, "MEMBER_ID": None, "IMAGE_ID": image, "IMAGE_NAME": f"{image}.tif", "IMAGE_TIME": taken(image),
                                           "ACTIVITY": words, "OBSERVER": who, "NOTE": "", "REVIEW_STATE": "", "UNSEEN_REASON": "", "CREATED_AT": made, "UPDATED_AT": made, "DELETED_AT": None} | more, "geometry": {"x": 139.7 + n / 100, "y": 35.4}})

    def image(head, hours, clock):
        return f"{head}_{datetime.fromtimestamp(NOW / 1000 - hours * 3600, timezone.utc):%Y%m%d}_{clock}"

    def taken(name):  # 画像の ID の日時（UTC）を撮像日時にする
        return int(datetime.strptime(name.split("_", 1)[1], "%Y%m%d_%H%M").replace(tzinfo=timezone.utc).timestamp() * 1000)

    one, two, cloudy = image("PNEO", 58, "0131"), image("S1A", 67, "2042"), image("PNEO", 58, "0205")
    slip, cloud = gone(3.1, "sato"), gone(20.2, "takahashi")
    for kind, words in ((CARGO, "停泊"), (CARGO, "荷役"), (BOX, "荷役"), ("船舶 > タンカー", "停泊"), ("船舶 > 漁船", "航行")):
        record(kind, one, words=words, **slip)
    for kind in (CARGO, "船舶 > タンカー", BOX):
        record(kind, two, who="高橋", **slip)
    record(CARGO, one, "ひかり丸", "入港", OBJECT_ID=uid(992_000), **slip)
    record(CARGO, one, "ひかり丸", "入港", OBJECT_ID=uid(992_000), CREATED_AT=NOW - HOUR)  # 削除の後に記録し直したもの
    for kind in (CARGO, "船舶 > タンカー"):
        record(kind, cloudy, words="", PRESENT=None, UNSEEN_REASON="雲", **cloud)
    record("船舶 > 支援船", image("WV3", 110, "0148"), "ＡＡ－101", who="渡辺", **gone(76, "watanabe"))
    record("航空機 > 輸送機", image("WV3", 210, "0152"), words="駐機", **gone(150, "sato") | {"UPDATED_DATE": NOW - 90 * HOUR, "UPDATED_USER": "tanaka"})
    server.add(RECORDS, out)

    def area(k, name, reason="", source="", **more):
        x = 139.6 + k / 10
        return {"attributes": {"AREA_ID": uid(995_000 + k), "IMAGE_ID": name, "IMAGE_NAME": f"{name}.tif", "IMAGE_TIME": taken(name), "UNSEEN_REASON": reason, "SOURCE": source, "OBSERVER": "鈴木", "CREATED_AT": taken(name) + 2 * HOUR} | more,
                "geometry": {"rings": [[[x, 35.3], [x + .1, 35.3], [x + .1, 35.4], [x, 35.4], [x, 35.3]]], "spatialReference": {"wkid": 4326}}}
    server.add(AREAS, [area(1, cloudy, "雲", **cloud | {"DELETED_AT": cloud["DELETED_AT"] - 1500}), area(2, image("S1A", 90, "2050"), source="AI誤検出", **gone(52, "watanabe"))])


print("records", base())
if "check" not in sys.argv:  # （利用者の表のチームは、見本のチームの表とそろえていない）
    server.settings(users=f"{server.rest}/People/FeatureServer/0")
for part in sys.argv[3:]:
    {"ships": ships, "news": news, "check": check, "deleted": deleted}[part]()
