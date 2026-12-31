"""統合データ分析の「稼働状況」の写真の見本: 確認する PC（scheduled_watch.py）が共有フォルダに残すファイルを、MIKAGE の決まり（core/uptime）で
30 時間分、5 分おきに作る。サーバーには何も問い合わせない。値はすべて例。

    python3 uptime.py <共有フォルダ>
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))))
from mikage.core.uptime.keys import UptimeSettings  # noqa: E402
from mikage.core.uptime.states import DAY, HOUR, MINUTE, NOTE, OK, STOP, Seen, follow, settle, work  # noqa: E402
from mikage.core.uptime.store import State, Store  # noqa: E402
from mikage.core.uptime.things import _job_seen, clock  # noqa: E402
from mikage.core.uptime.watch_job import changes  # noqa: E402

GIS, FILES = "gis.example", "nas"


def looked(now: int, end: int, settings: UptimeSettings) -> list[Seen]:
    """1 回の確認で判明したこと（end は最後の回）。"""
    left = end - now

    def service(key: str, name: str, value: str, stopped: bool = False) -> Seen:
        what = {"title": f"{name}の読み取りに失敗", "why": "Unable to complete operation. (400): ORA-12514: TNS:listener does not currently know of service", "affects": "使用不可になる機能: 観測記録・撮像依頼・分担・チケット管理",
                "hints": "ArcGIS Server Manager でサービスが「開始」か。他のサービスも同時に停止した場合は Oracle が動作しているか"} if stopped else {}
        return Seen(f"service:{key}", "arcgis", name, STOP if stopped else OK, "エラー" if stopped else value, place=GIS, needs=2, **what)

    def job(tool: str, name: str, pc: str, ran: int, log: str, said: str) -> Seen:
        return _job_seen({"tool": tool, "pc": pc, "startedAt": ran, "endedAt": ran + 7000, "last": said, "log": log}, name, settings, now)

    last = end - 13 * HOUR  # 光学の画像の、最後の登録
    age = now - last
    late = {"title": "衛星画像（光学）の登録が上限を超過", "why": f"最後の登録は {clock(last, now)}。12 時間を超えて新しい登録がない", "affects": "新しい画像が画像カタログと新着画像に表示されない",
            "hints": "画像を登録する処理が動作しているか。その時間に撮像がなかっただけの場合は、設定の uptime.imageHours を延ばす"} if age > 12 * HOUR else {}
    return [
        Seen("portal", "arcgis", "ポータル", OK, "応答 0.3 秒", place="portal.example"),
        Seen("site", "arcgis", "ArcGIS Server", OK, "応答 0.2 秒", place=GIS),
        service("MIKAGE", "MIKAGE の表（MIKAGE）", "1 件の読み取り 0.4 秒", 12 * HOUR + 15 * MINUTE <= left <= 12 * HOUR + 30 * MINUTE),
        service("CATALOG", "画像カタログ（CATALOG）", "1 件の読み取り 0.6 秒"),
        service("DAILY", "日次の計算（Web ツール）（MikageDaily）", "応答 0.3 秒"),
        Seen("certificate", "arcgis", f"サーバー証明書（{GIS}）", OK, "残り 212 日", place=GIS),
        Seen("tables", "arcgis", "属性と編集の可否", OK, "46 件を点検: 問題 0・注意 2"),
        Seen("catalog:光学", "images", "衛星画像（光学）", NOTE if late else OK, f"最後の登録 {clock(last, now)}（{max(age, 0) // HOUR} 時間前・上限 12 時間）", **late),
        Seen("catalog:SAR", "images", "衛星画像（SAR）", OK, f"最後の登録 {clock(now - 43 * MINUTE, now)}（43 分前・上限 6 時間）"),
        Seen("folder", "images", "画像フォルダ", OK, "接続可・空き 18%（21.4 TB）", place=FILES),
        Seen("results", "jobs", "結果の共有フォルダ", OK, "接続可・空き 41%（3.2 TB）", place=FILES),
        # 定期照合は、105 分前から実行がない
        job("scheduled_follow", "定期照合", "GIS-PC02", min(now - MINUTE, end - 105 * MINUTE), f"follow-{time.strftime('%Y%m%d', time.localtime((end - 105 * MINUTE) / 1000))}.log", "終了（6.8 秒）"),
        job("scheduled_tickets", "チケットの定期処理", "GIS-PC03", now - 2 * MINUTE, "tickets.log", "終了（1.9 秒）"),
        Seen("tle", "orbit", "衛星の TLE", NOTE, "14 日以上前の衛星 3 機（全 41 機）", title="TLE が古い衛星 3 機", why="SAT-A（21 日前）、SAT-B（17 日前）、SAT-C（15 日前）", affects="撮像の時刻と範囲の予測に誤差が発生", hints="衛星カタログの TLE を更新する"),
        Seen("forecast", "orbit", "雲量予報ファイル", OK, f"初期時刻 {clock(end - 7 * HOUR, now)}（7 時間前）"),
    ]


def main() -> None:
    folder = sys.argv[1]
    end = int(time.time() * 1000)
    os.makedirs(folder, exist_ok=True)
    pc = "GIS-PC01"
    settings = UptimeSettings(folder=folder, job_minutes={"scheduled_follow": 5, "scheduled_tickets": 5})
    kept = Store(folder, folder, pc)
    mute = {"id": "INC-MUTE", "from": end - 3 * DAY, "until": end - 3 * DAY + 20 * MINUTE, "by": "sato", "title": "サービスの再公開"}
    before = State()
    for now in range(end - 30 * HOUR, end + 1, 5 * MINUTE):
        items = {s.id: settle(before.items.get(s.id), s, now) for s in looked(now, end, settings)}
        incidents = follow(before.incidents, items, now)
        if not before.items:
            incidents = work(work(incidents, mute, end - 3 * DAY), None, now)
        for i in incidents:
            if i["level"] == STOP:
                i["ticket"] = "TKT-000128" if "MIKAGE" in i["title"] else "TKT-000131"
                i["mail"] = {"stop": i["mail"]["stop"] or now, "back": i["mail"]["back"] or (now if i["to"] else None)}
        state = State(now, pc, items, incidents, {"minutes": 5, "mail": True})
        kept.add_line(state, changes(before.items, items))
        before = state
    kept.save(before)


if __name__ == "__main__":
    main()
