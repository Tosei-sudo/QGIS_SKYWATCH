"""統合データ分析の「ログ分析」の写真の見本: 時計が 42 秒進んだ模擬サーバーと、3 人分の監査ログ（きょうの朝から）。値はすべて例。

    python3 logs.py <作業フォルダ> [--versions]

作業フォルダに config.json（設定ファイル）・here（この PC の監査ログ）・shared（全員分）を作り、「準備完了」を出してから、模擬サーバーを動かし続ける。
--versions: 「MIKAGE のバージョン」のために、9 台分の起動の行も残す。
"""
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))))
from mikage.core import audit, errors  # noqa: E402
from mikage.core.audit import AuditLog, AuditSettings  # noqa: E402
from mikage.core.config import load_jsonc, read_config_file  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training.server import Service, make_handler, open_data  # noqa: E402

AHEAD, DAY = 42.0, 86400
JST = timezone(timedelta(hours=9))
ORA = "Error performing apply edits operation Error: Underlying DBMS error [ORA-01438: value larger than specified precision allowed for this column] [MIKAGE.TBL_OBSERVATION]"
#: 人: PC と、その時計の遅れ・進み（秒）
PEOPLE = {"sato": ("PC-01", 0.0), "suzuki": ("PC-02", -8.0), "tanaka": ("PC-03", 3.0)}
#: 人・PC・バージョンの作成日（何日前。なしは日時なし）・何日前の何時に起動・最後の記録
VERSIONS = [("kato", "PC-07", None, 6, (9, 2), (17, 31)), ("yamada", "PC-05", None, 1, (8, 55), (18, 10)), ("suzuki", "PC-02", 14, 0, (8, 41), (11, 2)), ("tanaka", "PC-03", 14, 0, (9, 10), (11, 20)),
            ("sato", "PC-11", 3, 2, (13, 15), (15, 48)), ("sato", "PC-01", 0, 0, (9, 52), (11, 45)), ("ito", "PC-04", 0, 0, (10, 3), (11, 38)), ("nakamura", "PC-06", 0, 0, (10, 20), (11, 44)),
            ("kobayashi", "PC-08", 0, 0, (10, 41), (11, 31))]


def main() -> None:
    out = os.path.abspath(sys.argv[1])
    os.makedirs(os.path.join(out, "shared"), exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    files = os.path.join(out, "data", "files")
    service = Service(open_data(os.path.join(out, "data"), base, reset=True, log=lambda _t: None), log=lambda _t: None)
    service.server_logs, service.clock_ahead = [], AHEAD
    server.RequestHandlerClass = make_handler(service, files, True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    plain, target = os.path.join(out, "plain.jsonc"), os.path.join(out, "config.json")
    sample.write_config(plain, base, files)
    with open(plain, encoding="utf-8-sig") as f:
        raw = load_jsonc(f.read())
    raw["auditLog"] = {"folder": os.path.join(out, "shared", "{computer}")}
    with open(target, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)
    config, _problems = read_config_file(target)
    settings = AuditSettings(folder=raw["auditLog"]["folder"])
    observations, rest = config.observation_stores[0].url, f"{base}/arcgis/rest/services"
    requests, events = f"{rest}/Requests/FeatureServer/0", f"{rest}/Events/FeatureServer/0"

    now = time.time()
    day = datetime.now(JST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    clock = lambda h, m, s=0.0: day + h * 3600 + m * 60 + s  # noqa: E731
    back = min(0.0, now - 300 - clock(11, 45))  # きょうの 11:50 より前に撮るときは、全体を前にずらす
    at = lambda h, m, s=0.0: clock(h, m, s) + back  # noqa: E731
    stamp = lambda t: datetime.fromtimestamp(t, JST).isoformat(timespec="milliseconds")  # noqa: E731
    today = datetime.fromtimestamp(day + back + DAY - 1 if back else day, JST).strftime("%Y%m%d")
    entries: dict[str, list] = {who: [] for who in PEOPLE}

    def said(when, text, source, user, level="SEVERE", code=10837, method="ApplyEdits"):
        service.server_logs.append({"type": level, "message": text, "time": round((when + AHEAD) * 1000), "source": source, "machine": "GISSERVER.EXAMPLE", "user": user,
                                    "code": code, "elapsed": "0.21", "process": "4392", "thread": "1", "methodName": method, "requestID": f"r{when}"})

    def refused(who, when, x, y, more):
        rows = [{"columns": {"PIXEL_X": x, "PIXEL_Y": y + 31.5 * i, "WIDTH_M": 11.2, "LENGTH_M": 64.75, "HEADING": 214.0, "QUANTITY": 1}, "chars": {"NOTE": 14, "KIND": 6}} for i in range(1 + more)]
        said(when - 0.25, ORA, "Observations.MapServer", who)
        entries[who] += [(when, "edit", "add", {"target": observations, "result": "failed", "count": 1 + more, "error": "Unable to complete operation.",
                                                "detail": {"layer": "観測記録", "failed": 1 + more, "ms": 430, "refused": rows}}),
                         (when + 0.4, "error", "message", {"result": "error", "error": "観測記録の保存に失敗: Unable to complete operation.", "detail": {"level": "critical"}})]

    # 数値の桁が足りずに拒否された保存（3 人・6 回）
    for who, h, m, s, x, y, more in [("sato", 9, 12, 14.2, 2310.25, 157587.99, 0), ("sato", 9, 12, 51.0, 2310.25, 157587.99, 0), ("suzuki", 10, 3, 22.7, 8120.5, 188004.25, 1),
                                     ("suzuki", 10, 9, 5.1, 8231.0, 188310.75, 0), ("tanaka", 10, 48, 40.6, 5120.0, 143220.5, 2), ("sato", 11, 41, 7.9, 12345.75, 157590.25, 0)]:
        refused(who, at(h, m, s), x, y, more)
    said(at(11, 41, 7.75), "Error executing apply edits on layer 0 of service Observations.", "Rest", "", "WARNING", 9029, "")
    service.server_logs[-1]["requestID"] = service.server_logs[-2]["requestID"]
    # サービスの空き待ち・サインインの期限・ファイルの保存・データベースの切断
    for i, (who, h, m) in enumerate([("tanaka", 9, 58), ("tanaka", 9, 59), ("suzuki", 10, 1)]):
        when = at(h, m, 12.3 * i)
        entries[who].append((when, "edit", "update", {"target": requests, "result": "error", "count": 1, "error": errors.tagged(errors.text("E102"), "E102"), "detail": {"layer": "撮像依頼", "ms": 60000}}))
        said(when - 20, "The maximum wait time for the service Requests.MapServer has been exceeded.", "Requests.MapServer", who, "WARNING", 8252, "")
    entries["suzuki"].append((at(9, 1, 3), "error", "task", {"result": "error", "target": "画像カタログの検索", "error": errors.tagged(errors.text("E201"), "E201"), "detail": {}}))
    entries["sato"].append((at(11, 20, 3), "error", "file-save", {"result": "error", "target": "D:/out/一覧.csv", "error": errors.describe(PermissionError(13, "Permission denied"))[0], "detail": {}}))
    said(at(11, 41, 30.2), "The database connection was lost. ORA-03113: end-of-file on communication channel", "Harbor.MapServer", "gisadmin", "SEVERE", 10837, "")

    # Web（統合データ分析）のエラーと操作（detail.at: 起きた時刻）
    def web(who, when, kind, action, address, late=2.0, **fields):
        detail = {"page": "統合データ分析", **fields.pop("detail", {}), "at": stamp(when + PEOPLE[who][1])}
        entries[who].append((when + late, kind, action, {"target": address, "result": "ok", **fields, "detail": detail}))

    board = "ダッシュボード「朝の確認」"
    for who, h, m, s in [("sato", 11, 38, 2.4), ("tanaka", 10, 14, 51.0), ("suzuki", 10, 15, 20.0)]:
        web(who, at(h, m, s), "open", "web-dashboard", "朝の確認", late=0.02, detail={"id": "DB-7K2M9QXA"})
    for who, h, m, s, ms in [("tanaka", 10, 14, 58.3, 6210), ("suzuki", 10, 15, 27.9, 5980), ("sato", 11, 38, 9.6, 6040)]:
        web(who, at(h, m, s), "error", "web-read", events, result="error", error="Unable to perform query operation.", detail={"screen": board, "panels": ["イベントの推移", "イベントの地図"], "ms": ms})
        said(at(h, m, s) - 0.3, "Unable to perform query operation. Underlying DBMS error [ORA-01652: unable to extend temp segment by 128 in tablespace TEMP] [MIKAGE.TBL_EVENT]", "Events.MapServer", who, method="Query")
    web("sato", at(11, 38, 5.1), "error", "web-shown", "", result="error", error="式の実行に失敗（2 行目）: Cannot read properties of undefined (reading '…')", detail={"screen": board, "panels": ["依頼の残り"]})
    web("tanaka", at(11, 2, 40), "edit", "web-daily", f"{rest}/MikageDaily/GPServer/DailyPlan", late=0.02, detail={"ms": 8420})

    # 成功した操作
    for who, h, m, s, name in [("sato", 9, 5, 0, "003"), ("sato", 11, 40, 52.3, "011"), ("suzuki", 9, 40, 0, "007"), ("tanaka", 10, 30, 0, "009")]:
        entries[who].append((at(h, m, s), "open", "image", {"target": f"IMG-{today}-{name}", "result": "ok"}))
    for who, h, m, n in [("sato", 9, 30, 4), ("sato", 10, 20, 7), ("suzuki", 10, 40, 3), ("tanaka", 11, 10, 6)]:
        entries[who].append((at(h, m, 9), "edit", "add", {"target": observations, "result": "ok", "count": n, "detail": {"layer": "観測記録"}}))
    service.server_logs.sort(key=lambda r: r["time"])

    audit.computer_name = lambda: "PC-01"
    for who, (pc, off) in PEOPLE.items():
        log = AuditLog(os.path.join(out, "here" if pc == "PC-01" else pc), settings, session=who, user=who, computer=pc)
        log.write([(at(9, 0) + off, "session", "clock", {"result": "ok", "detail": {"offsets": {"127.0.0.1": round(AHEAD - off, 2)}}})]
                  + [(when + off, *what) for when, *what in sorted(entries[who], key=lambda e: e[0])])
        assert not log.send(now).error
    for i, (who, pc, made, ago, start, end) in enumerate(VERSIONS if "--versions" in sys.argv else []):
        plugin = "0.4.0" if made is None else f"0.4.0.{datetime.fromtimestamp(at(8, 20) - made * DAY, timezone.utc):%Y%m%d%H%M%S}"
        log = AuditLog(os.path.join(out, f"v{i}"), settings, session=f"v{i}", user=who, computer=pc)
        log.write([(at(*start) - ago * DAY, "session", "start", {"result": "ok", "detail": {"plugin": plugin, "qgis": "3.34.4-Prizren"}}),
                   (at(*end) - ago * DAY, "open", "image", {"target": f"IMG-{today}-020", "result": "ok"})])
        assert not log.send(now).error
    print("準備完了", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.pause()


if __name__ == "__main__":
    main()
