"""チケット（tkt-*）の撮影のデータ: 3 つのプロジェクトと約 40 件を、数人が 1 か月ほど使ったように登録する。

使い方: tickets.py <データのフォルダ> <サービスのアドレス> [levels]
levels: 機密区分つき。日時は撮る日から逆算する。人の名前とデータはすべて架空。最後に、写す場面で使う ID を JSON で出力する。
"""
import json
import random
import struct
import sys
import zlib
from datetime import datetime

from common import DAY, HOUR, JST, MINUTE, NOW, Server

from mikage.core import classification
from mikage.core.tickets.api import TicketDesk
from mikage.core.tickets.rules import day_end

LEVELS = {
    "levels": [{"code": "0", "name": "公開"}, {"code": "1", "name": "注意", "mark": "【注】", "color": "#1d4ed8"},
               {"code": "2", "name": "秘密", "mark": "【秘】", "color": "#c2410c", "note": "複製は許可制"}, {"code": "3", "name": "極秘", "mark": "【極】", "color": "#991b1b", "note": "取扱者限り"}],
    "categories": [{"code": "B", "name": "営業情報", "mark": "営業"}, {"code": "T", "name": "技術情報", "mark": "技術"}],
    "default": "公開", "tables": {"TBL_TICKET": "注意"}}
TEAMS = "Requests/FeatureServer/2"
D, B, A = "TP-FEEDBACK", "WORK", "AI"  # 開発・業務・AI


def day(days: float) -> datetime:
    """days 日後の日付（日本時間）。"""
    return datetime.fromtimestamp((NOW + days * DAY) / 1000, JST)


def month(days: float) -> str:
    return f"{day(days).month} 月"


def half(days: float) -> str:
    """スプリントの名前（真ん中の日の月と前半・後半）。"""
    return f"{month(days)}{'前半' if day(days).day <= 15 else '後半'}"


# (プロジェクト, 何日前, 報告, 種類, 部品, 題名, 優先度, 影響, 期限(日後), 担当, 進んだ状態と何日前, スプリント(0 前・1 今・2 次), リリース(0 今・1 次), 見積もり, ラベル, 内容)
ROWS = [
    (D, 27, "yamada", "不具合", "観測記録", "観測記録の保存で「値が列の桁数を超過」と表示される", "HIGH", "STOP", -20, "sudo", [("受付済み", 27), ("対応中", 26), ("確認待ち", 24), ("完了", 22)], 0, 0, 6, ["保存"], "幅を 6 桁で入力すると保存できない。"),
    (D, 26, "sato", "要望", "観測記録", "同じ対象物を続けて記録するとき、種別を引き継ぎたい", "MIDDLE", "HARD", -16, "ito", [("受付済み", 25), ("対応中", 23), ("完了", 17)], 0, 0, 5, ["入力"], ""),
    (D, 25, "suzuki", "質問", "設定・配布", "新しい PC に入れ替えたときの設定の移し方", "LOW", "MINOR", None, "sudo", [("完了", 24)], None, None, None, [], ""),
    (D, 22, "tanaka", "不具合", "統合データ分析", "ダッシュボードの地図で背景地図が消える", "HIGH", "HARD", -14, "ito", [("受付済み", 22), ("対応中", 20), ("完了", 15)], 0, 0, 8, ["地図"], "東へ移動すると背景が白くなる。"),
    (D, 20, "kobayashi", "要望", "撮像依頼・撮像計画", "撮像依頼を複製して日付だけ変更したい", "MIDDLE", "HARD", -10, "ito", [("受付済み", 19), ("対応しない", 16)], None, None, None, [], ""),
    (D, 18, "yamada", "不具合", "QGIS の画面", "観測記録ドックの文字が重なる（表示倍率 150 %）", "MIDDLE", "MINOR", -8, "sudo", [("受付済み", 18), ("対応中", 12), ("確認待ち", 10), ("完了", 9)], 0, 0, 3, ["表示"], ""),
    (D, 14, "sato", "要望", "統合データ分析", "ガントチャートに前後関係の線を表示", "MIDDLE", "", -4, "ito", [("受付済み", 13), ("対応中", 11), ("完了", 5)], 1, 0, 10, ["ガント"], ""),
    (D, 13, "tanaka", "不具合", "統合データ分析", "日照域の境目が 1 日ずれて表示される", "HIGH", "HARD", -6, "sudo", [("受付済み", 13), ("対応中", 9), ("完了", 7)], 1, 0, 4, ["日照"], ""),
    (D, 11, "suzuki", "不具合", "観測記録", "画像を切り替えると、前の画像の印が残る", "HIGH", "HARD", -1, "ito", [("受付済み", 11), ("対応中", 6), ("確認待ち", 2)], 1, 0, 6, ["表示"], "継続の印だけが残る。"),
    (D, 9, "yamada", "要望", "設定・配布", "設定ファイルをポータルから配布したい", "HIGH", "", 0, "sudo", [("受付済み", 9), ("対応中", 7), ("完了", 1)], 1, 0, 12, ["配布"], ""),
    (D, 8, "sudo", "作業", "設定・配布", "次のデプロイの手順書を修正", "HIGH", "", 1, "sudo", [("受付済み", 8), ("対応中", 3)], 1, 0, 4, ["配布"], ""),
    (D, 7, "kobayashi", "不具合", "観測記録", "保存を押しても反応がないことがある", "URGENT", "STOP", -2, "sudo", [("受付済み", 7), ("対応中", 4)], 1, 0, 8, ["保存", "急ぎ"], "午前中に 3 回発生した。再度押すと保存できる。"),
    (D, 6, "sato", "要望", "統合データ分析", "かんばんの列を折りたたみたい", "LOW", "MINOR", 20, "", [("受付済み", 5)], 2, 1, 3, [], ""),
    (D, 5, "tanaka", "不具合", "撮像依頼・撮像計画", "撮像計画の CSV の時刻が協定世界時のまま", "HIGH", "HARD", 2, "ito", [("受付済み", 5), ("対応中", 1)], 1, 0, 3, ["時刻"], ""),
    (D, 4, "suzuki", "不具合", "統合データ分析", "SQL の結果を PowerPoint に出力すると凡例が切れる", "MIDDLE", "MINOR", 9, "ito", [("受付済み", 4)], 2, 1, 4, ["出力"], ""),
    (D, 3, "yamada", "要望", "観測記録", "動画のシーンカットを画像と同じように記録したい", "MIDDLE", "HARD", 30, "sudo", [("受付済み", 3)], 2, 1, 16, ["動画"], ""),
    (D, 2, "kobayashi", "不具合", "観測記録", "地名の一覧が表示されるまで 5 秒かかる", "MIDDLE", "HARD", 7, "", [], None, None, None, ["速度"], ""),
    (D, 1, "sato", "質問", "観測記録", "確度「推定」と「可能性」の使い分け", "LOW", "MINOR", None, "", [], None, None, None, [], ""),
    (D, 1, "suzuki", "不具合", "QGIS の画面", "通報の書式を選択すると「E305」が表示される", "HIGH", "STOP", 1, "", [], None, None, None, ["保存"], "書式「速報」だけで発生する。"),
    (D, 0.4, "tanaka", "要望", "QGIS の画面", "不具合・要望の連絡にキャプチャを 2 枚添付したい", "LOW", "MINOR", None, "", [], None, None, None, [], ""),
    (B, 21, "sudo", "定例", "", f"{month(-14)}の撮像依頼の見直し", "MIDDLE", "", -12, "yamada", [("作業中", 18), ("上長確認", 13), ("完了", 12)], None, None, 4, [], ""),
    (B, 15, "yamada", "調整", "", "連休中の撮像の分担を決定", "HIGH", "", -3, "tanaka", [("作業中", 12), ("上長確認", 4), ("完了", 3)], None, None, 3, ["連休"], ""),
    (B, 10, "tanaka", "問い合わせ", "", "港湾の画像の再取得を衛星会社に確認", "HIGH", "", -1, "tanaka", [("作業中", 8)], None, None, 2, ["画像"], ""),
    (B, 6, "sudo", "作業", "", "関心地域の名前を統一", "MIDDLE", "", 5, "yamada", [("作業中", 5)], None, None, 5, [], ""),
    (B, 5, "sato", "作業", "", f"{month(20)}の撮像上限の配分案を作成", "HIGH", "", 3, "sato", [("作業中", 3), ("上長確認", 1)], None, None, 6, ["上限"], ""),
    (B, 3, "yamada", "調整", "", "合同訓練の日の撮像の優先順位", "MIDDLE", "", 12, "", [], None, None, None, [], ""),
    (B, 2, "suzuki", "問い合わせ", "", "SAR 画像の保存期間の問い合わせ", "LOW", "", 8, "", [], None, None, None, [], ""),
    (B, 1, "sudo", "定例", "", f"{month(20)}の撮像依頼の見直し", "MIDDLE", "", 14, "yamada", [], None, None, 4, [], ""),
    (A, 24, "sato", "モデルの学習", "", "船舶の検出モデル v5 の学習", "HIGH", "", -5, "suzuki", [("データ準備", 22), ("学習中", 14), ("評価", 7)], None, None, 24, ["船舶"], ""),
    (A, 19, "suzuki", "誤検出の改善", "", "防波堤を船舶と誤検出", "HIGH", "", 4, "suzuki", [("データ準備", 15), ("学習中", 6)], None, None, 10, ["船舶"], ""),
    (A, 16, "sato", "教師データ", "", "雪のある港の教師データを 200 枚追加", "MIDDLE", "", 6, "ito", [("データ準備", 9)], None, None, 16, ["教師データ"], ""),
    (A, 12, "yamada", "誤検出の改善", "", "駐機場の車両を航空機と誤検出", "MIDDLE", "", 10, "", [], None, None, 8, ["航空機"], ""),
    (A, 9, "sato", "評価", "", "SAR 画像での検出率を比較", "MIDDLE", "", 12, "sato", [("データ準備", 4)], None, None, 6, ["SAR"], ""),
    (A, 4, "suzuki", "モデルの学習", "", "移動式クレーンの検出モデル", "LOW", "", 25, "", [], None, None, 30, [], ""),
    (A, 20, "sato", "モデルの学習", "", "航空機の検出モデル v3 の学習", "MIDDLE", "", -9, "sato", [("データ準備", 19), ("学習中", 17), ("評価", 12)], None, None, 20, ["航空機"], ""),
]
DEPLOY, HOT, WIDTH, MARKS = "次のデプロイの手順書を修正", "保存を押しても反応がないことがある", "観測記録の保存で「値が列の桁数を超過」と表示される", "画像を切り替えると、前の画像の印が残る"
SHIPS, WALL, SNOW, PLANES = "船舶の検出モデル v5 の学習", "防波堤を船舶と誤検出", "雪のある港の教師データを 200 枚追加", "航空機の検出モデル v3 の学習"
CSV, CARDS, VIDEO, LEGEND = "撮像計画の CSV の時刻が協定世界時のまま", "かんばんの列を折りたたみたい", "動画のシーンカットを画像と同じように記録したい", "SQL の結果を PowerPoint に出力すると凡例が切れる"
SAR, NAMES, SHARE, AGAIN = "SAR 画像での検出率を比較", "関心地域の名前を統一", f"{month(20)}の撮像上限の配分案を作成", "港湾の画像の再取得を衛星会社に確認"


def png(w: int, h: int) -> bytes:
    """添付の画像（うすい市松模様）。"""
    raw = b"".join(b"\0" + bytes(v for x in range(w) for v in ((230, 236, 245) if y < 40 else (250, 250, 250) if (x // 80 + y // 60) % 2 else (240, 243, 248))) for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Story:
    """時計を進めながら、人ごとの窓口で登録する。"""

    def __init__(self, server: Server):
        self.server, self.clock, self.rnd = server, 0, random.Random(7)

    def tick(self, ms: int) -> int:
        self.clock = min(self.clock + ms, NOW - 1000)
        return self.clock

    def at(self, days: float, hour: int = 10) -> None:
        self.clock = min(NOW - MINUTE, day_end(NOW - days * DAY) - (24 - hour) * HOUR + self.rnd.randrange(50) * MINUTE)

    def desk(self, user: str) -> TicketDesk:
        return self.server.desk(TicketDesk, user, now=lambda: self.tick(1000))


def main(data: str, rest: str, *parts: str) -> None:
    server = Server(data, rest)
    config = server.settings(users=f"{rest}/People/FeatureServer/0", **({"classification": LEVELS} if "levels" in parts else {}))
    if "levels" in parts:
        from mikage.core.config import parse_config
        classification.use(parse_config(config)[0].classification)
    server.update(TEAMS, [{"OBJECTID": r["OBJECTID"], "MEMBERS": {"第1班": "sudo, yamada, tanaka", "第2班": "sato, suzuki"}[r["GROUP_NAME"]]} for r in server.rows(TEAMS) if r["ACTIVE"]])
    story = Story(server)
    at, desk = story.at, story.desk

    def options(project: str) -> dict:
        return {(o["type"], o["name"]): o["id"] for o in desk("sudo").home()["options"] if o["project"] == project}

    def due(days: float) -> int:
        return day_end(NOW + days * DAY)

    def begin(days: float) -> int:
        return day_end(NOW + days * DAY) - DAY + 1000

    at(30)
    server.desk(TicketDesk, "sudo", True, lambda: story.tick(1000)).project_save({"id": D, "set": {"name": "MIKAGE の開発", "managers": ["sudo"], "description": "不具合・要望を受け付けて修正し、リリースするまで"}})
    biz = desk("yamada").project_save({"set": {"name": "撮像業務", "color": "#0d8f8f", "description": "定例の撮像依頼と、臨時の問い合わせ", "managers": ["sudo"],
                                               "createAll": False, "createTeams": ["TEAM-000001", "TEAM-000002"]}, "template": "WORK"})["project"]["id"]
    ai = desk("sato").project_save({"set": {"name": "AI モデル", "color": "#7a4fd0", "description": "検出モデルの学習・評価・公開と、誤検出の改善", "managers": ["sudo"]}, "template": "AI"})["project"]["id"]
    projects = {D: D, B: biz, A: ai}
    names = {p: options(p) for p in projects.values()}
    dev = names[D]

    def setting(project, kind, body, name="", shared=False):
        desk("sudo").setting_save({"project": project, "type": kind, "set": {"name": name, "body": body, "shared": shared}})

    setting(D, "SLA", {"hours": {"from": "09:00", "to": "18:00", "days": [1, 2, 3, 4, 5], "holidays": []},
                       "targets": {"URGENT": {"response": 60, "resolve": 540}, "HIGH": {"response": 240, "resolve": 1620}, "MIDDLE": {"response": 540, "resolve": 5400}}})
    setting(D, "FIELD", {"fields": [{"id": "F1", "name": "再現の手順", "type": "long"}, {"id": "F2", "name": "再現の有無", "type": "choice", "choices": ["毎回", "ときどき", "なし"]}],
                         "required": {dev[("STATE", "対応中")]: ["assignee"]}})
    setting(D, "RULE", {"on": "CREATE", "if": [{"field": "impact", "op": "is", "value": "STOP"}],
                        "then": [{"do": "set", "field": "priority", "value": "URGENT"}, {"do": "watch", "users": ["sudo"]}]}, "業務が停止する連絡は緊急に変更")
    setting(D, "RULE", {"on": "STALE", "days": 7, "if": [], "then": [{"do": "comment", "text": "7 日間更新がありません。状況を記入してください"}]}, "7 日間更新がないとき")
    setting(D, "TEMPLATE", {"set": {"title": "リリース作業", "kind": dev[("KIND", "作業")]}, "children": [{"title": "zip を作成"}, {"title": "手順書を修正"}, {"title": "全員に連絡"}]}, "リリース作業")
    setting(biz, "REPEAT", {"every": "WEEK", "n": 1, "days": [1], "at": "09:00", "from": NOW, "dueDays": 1, "set": {"title": "週次の撮像依頼の見直し", "kind": names[biz][("KIND", "定例")]}, "children": []}, "週次の見直し")
    setting(ai, "APPROVAL", {"kinds": [], "states": [names[ai][("STATE", "公開")]], "users": ["sudo", "yamada"], "teams": [], "count": 1, "self": False})
    setting("", "SEARCH", {"view": "list", "filter": {"assignee": ["@me"]}}, "自分の担当", True)

    def plan(kind, name, start, end, status, goal=""):
        return desk("sudo").plan_save({"project": D, "set": {"type": kind, "name": name, "start": begin(start), "end": due(end), "status": status, "goal": goal}})["plan"]["id"]

    sprints = [plan("SPRINT", half(-21), -28, -15, "ACTIVE", "観測記録の入力時間を短縮"), plan("SPRINT", half(-6), -14, 3, "ACTIVE", "0.5.0 のデプロイ"),
               plan("SPRINT", half(9), 4, 17, "PLANNED", "チケット管理の改善")]
    releases = [plan("RELEASE", "0.5.0", -28, 1, "ACTIVE", "観測記録の不具合の修正"), plan("RELEASE", "0.6.0", 2, 35, "PLANNED", "動画のシーンカット")]

    events, ids = [], {}
    for n, row in enumerate(ROWS):
        events.append((row[1], 0, n, ""))
        events += [(when, k + 1, n, state) for k, (state, when) in enumerate(row[10])]
    for days, k, n, state in sorted(events, key=lambda e: (-e[0], e[2], e[1])):
        code, _made, reporter, kind, part, title, priority, impact, due_in, assignee, _moves, sprint, release, estimate, labels, text = ROWS[n]
        o = names[projects[code]]
        at(days, 9 + (n * 3 + k * 2) % 8)
        if state:
            desk(assignee or "sudo").save({"id": ids[title], "set": {"state": o[("STATE", state)]}})
            continue
        values = {"title": title, "kind": o[("KIND", kind)], "priority": priority, "impact": impact, "body": text, "labels": labels, "foundVersion": "0.4.0" if kind == "不具合" else ""}
        if part:
            values["part"] = o[("PART", part)]
        if due_in is not None:
            values["due"] = due(due_in)
        if "E305" in title:
            seen = f"{day(-5):%Y%m%d}"
            values |= {"errorCode": "E305", "errorKey": "E305|TBL_ALERT|速報", "context": {
                "version": f"0.4.0.{day(-6):%Y%m%d}213000", "qgis": "3.34.4 / Qt 5.15.13", "os": "Windows 10", "error": "E305 サーバーが保存を拒否（TBL_ALERT: FORMAT_NAME）",
                "image": {"id": f"{seen}_OPT_0412", "name": f"東京湾 {day(-5):%Y-%m-%d}"}, "log": ["10:02:11 通報 書式の選択（速報）", "10:02:14 通報 保存", "10:02:15 通報 保存の失敗 E305"], "screen": "通報"}}
        ids[title] = desk(reporter).save({"project": projects[code], "set": values})["ticket"]["id"]
        if assignee:
            story.tick(35 * MINUTE)
            more = {"assignee": assignee, "sprint": "" if sprint is None else sprints[sprint], "release": "" if release is None else releases[release], "estimate": estimate}
            desk("sudo").save({"id": ids[title], "set": {f: v for f, v in more.items() if v}})

    hot = ids[HOT]
    for days, user, text in ((6.8, "sudo", "ログに同じ時刻の「E101」がありました。通信が切れた直後に押すと発生するようです。@小林 有線と無線のどちらでしたか。"),
                             (6.5, "kobayashi", "無線です。有線では発生していません。"), (3.5, "sudo", "再現しました。通信の待ちが重なったときに、ボタンが戻らない不具合です。"),
                             (0.3, "yamada", "第1班でも今朝 2 回発生しました。")):
        at(days, 11)
        desk(user).comment({"ticket": hot, "body": text})
    at(6.4)
    desk("kobayashi").attach({"ticket": hot, "name": "保存ボタン.png", "bytes": png(640, 400)})
    desk("sudo").attach({"ticket": hot, "name": "監査ログ_抜粋.txt", "bytes": "10:02:14 観測記録 保存\n10:02:44 通信 E101\n".encode()})
    for user in ("yamada", "sato", "tanaka"):
        at(0.3)
        desk(user).same({"ticket": hot})
    at(3)
    image = {"kind": "IMAGE", "id": f"{day(-10):%Y%m%d}_OPT_0398", "name": f"東京湾 {day(-10):%Y-%m-%d}"}
    sudo, sato = desk("sudo"), desk("sato")
    sudo.link({"ticket": hot, "type": "BLOCKS", "to": ids[DEPLOY]})
    sudo.link({"ticket": hot, "type": "RELATED", "to": ids[WIDTH]})
    sudo.link({"ticket": hot, "type": "ITEM", "item": image})
    sato.link({"ticket": ids[SNOW], "type": "BLOCKS", "to": ids[WALL]})
    sato.link({"ticket": ids[WALL], "type": "BLOCKS", "to": ids[SHIPS]})
    for title, start in ((DEPLOY, -3), (HOT, -4), (MARKS, -6), (CSV, -1), (LEGEND, 8), (CARDS, 9), (VIDEO, 10), (SHIPS, -22), (WALL, -15), (SNOW, -9), (SAR, -4), (NAMES, -5), (SHARE, -3)):
        sudo.save({"id": ids[title], "set": {"start": begin(start)}})
    for n, title in enumerate(("押した印を表示", "二重の送信を防止", "通信の待ちを再試行")):
        at(3.4 - n / 10)
        child = sudo.save({"project": D, "set": {"title": f"保存ボタン: {title}", "kind": dev[("KIND", "作業")], "part": dev[("PART", "観測記録")], "parent": hot, "assignee": "sudo",
                                                 "sprint": sprints[1], "release": releases[0], "estimate": 2}})["ticket"]["id"]
        if n == 0:
            at(1.5)
            sudo.save({"id": child, "set": {"state": dev[("STATE", "完了")]}})
    for days, user, title, hours, note in ((6, "sudo", HOT, 1.5, "ログの確認"), (3, "sudo", HOT, 3, "再現と修正"), (2, "sudo", DEPLOY, 2, ""), (5, "ito", MARKS, 4, ""), (2, "ito", MARKS, 2.5, "確認の準備"),
                                           (10, "ito", "ガントチャートに前後関係の線を表示", 7, ""), (8, "sudo", "日照域の境目が 1 日ずれて表示される", 3, ""), (5, "sudo", "設定ファイルをポータルから配布したい", 9, ""),
                                           (12, "suzuki", SHIPS, 10, ""), (4, "yamada", NAMES, 2, "")):
        at(days, 17)
        desk(user).work({"ticket": ids[title], "hours": hours, "at": story.clock, "note": note})
    at(1)
    desk("suzuki").approval({"ticket": ids[SHIPS], "action": "request", "note": "再現率 91 %、適合率 88 %。v4 より 4 ポイント上"})
    at(12)
    desk("sato").approval({"ticket": ids[PLANES], "action": "request", "note": "評価の結果を添付"})
    desk("sudo").approval({"ticket": ids[PLANES], "action": "approve"})
    at(9)
    desk("sato").save({"id": ids[PLANES], "set": {"state": names[ai][("STATE", "公開")]}})
    at(14)
    desk("sudo").plan_finish({"id": sprints[0], "to": sprints[1]})
    if "levels" in parts:
        at(0.5)
        desk("sudo").project_save({"id": D, "set": {"maxLevel": "2"}})
        for title, level in ((HOT, "2//T"), (DEPLOY, "2"), (CSV, "2//B"), (SHIPS, "3//T"), (AGAIN, "2//B"), (SHARE, "3//B")):
            sudo.save({"id": ids[title], "set": {"level": level}})

    # 状態を進める自動化。最後に登録するので、上の動きには影響しない
    story.clock = NOW - 9 * HOUR

    def forward(project, name, state, on, **body):
        setting(project, "RULE", {"on": on, "if": [], "then": [{"do": "set", "field": "state", "value": names[project][("STATE", state)]}], **body}, name)

    forward(D, "報告者の返信で作業に戻す", "対応中", "REPLY", **{"if": [{"field": "state", "op": "in", "value": [dev[("STATE", "確認待ち")], dev[("STATE", "保留")]]}]})
    forward(D, "サブチケットがすべて完了したら確認待ちへ", "確認待ち", "CHILDREN")
    forward(biz, "撮像が済んだら作業中へ", "作業中", "DATA", data="SHOT")
    forward(biz, "判読が済んだら上長確認へ", "上長確認", "DATA", data="READ")
    forward(ai, "承認されたら公開", "公開", "APPROVED")
    forward(ai, "差し戻されたらデータ準備へ", "データ準備", "RETURNED")
    forward(ai, "学習が終わったら評価へ", "評価", "DATA", data="TRAINED")
    desk("tanaka").link({"ticket": ids[AGAIN], "type": "ITEM", "item": image})
    numbers = {r["id"]: r["no"] for r in desk("sudo").list()["rows"]}
    print(json.dumps({"dev": D, "work": biz, "ai": ai, "hot": numbers[hot], "marks": numbers[ids[MARKS]], "until": f"{day(3).month}/{day(3).day}"}))


if __name__ == "__main__":
    main(*sys.argv[1:])
