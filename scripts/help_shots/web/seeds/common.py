"""撮影のデータを模擬サーバーに追加するときの共通部分（seeds/*.py から使う）。

日時は撮る日を基準にする: ago(3, "10:30") は 3 日前の 10:30（日本時間）。
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), *[os.pardir] * 4))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from mikage.core.config import load_jsonc  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = int(datetime.now(JST).timestamp() * 1000)
MINUTE, HOUR, DAY = 60_000, 3_600_000, 86_400_000
RECORDS, CLASSES, AREAS, MEMBERS = (f"Observations/FeatureServer/{n}" for n in range(4))
CATALOG, RULES, REQUESTS, BOARDS = "Catalog/FeatureServer/0", "Alerts/FeatureServer/0", "Requests/FeatureServer/0", "Dashboards/FeatureServer/0"
#: 写真に写る人: 利用者名 → 記録者名・チーム（すべて架空）
PEOPLE = {"suzuki": ("鈴木", "第1班"), "sato": ("佐藤", "第2班"), "takahashi": ("高橋", "第3班"), "ito": ("伊藤", "第1班"), "watanabe": ("渡辺", "第3班"),
          "tanaka": ("田中", "第2班"), "yamada": ("山田", "第1班"), "kobayashi": ("小林", "第2班"), "sudo": ("須藤", "第1班")}


def ago(days: float, clock: str = "") -> int:
    """days 日前のミリ秒。clock（"9:30"）があれば、その日の日本時間のその時刻。"""
    if not clock:
        return NOW - int(days * DAY)
    h, m = map(int, clock.split(":"))
    return int((datetime.now(JST).replace(hour=h, minute=m, second=0, microsecond=0) - timedelta(days=days)).timestamp() * 1000)


def uid(n: int) -> str:
    return f"0000dddd-0000-0000-0000-{n:012d}"


class Server:
    """模擬サーバー 1 つ（データのフォルダと、サービスのアドレス）。"""

    def __init__(self, data: str, rest: str):
        self.data, self.rest = data, rest
        self.config = os.path.join(data, "config.mock.jsonc")
        self._desks = None
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def ask(self, path: str, **form) -> dict:
        form = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in form.items()}
        with self._open(f"{self.rest}/{path}", urllib.parse.urlencode({**form, "f": "json"}).encode()) as r:
            answer = json.load(r)
        bad = answer.get("error") or [x for k in ("addResults", "updateResults") for x in answer.get(k, []) if not x["success"]]
        if bad:
            raise SystemExit(f"{path}: {bad}")
        return answer

    def rows(self, layer: str, where: str = "1=1") -> list:
        out = []
        while True:  # 一度に返る件数に上限がある
            page = self.ask(f"{layer}/query", where=where, outFields="*", returnGeometry="false", orderByFields="OBJECTID", resultOffset=str(len(out)))
            out += [f["attributes"] for f in page["features"]]
            if not page.get("exceededTransferLimit"):
                return out

    def add(self, layer: str, rows: list) -> None:
        """rows: 属性の辞書か、{"attributes", "geometry"}。"""
        features = [r if "attributes" in r else {"attributes": r} for r in rows]
        for i in range(0, len(features), 500):
            self.ask(f"{layer}/addFeatures", features=features[i:i + 500])

    def update(self, layer: str, rows: list) -> None:
        for i in range(0, len(rows), 500):
            self.ask(f"{layer}/updateFeatures", features=[{"attributes": r} for r in rows[i:i + 500]])

    def settings(self, **more) -> dict:
        """設定ファイルのキーを書き足す（書き足した後の設定を返す）。"""
        with open(self.config, encoding="utf-8") as f:
            config = load_jsonc(f.read()) | more
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=1)
        self._desks = None
        return config

    def desk(self, kind, user: str, manager: bool = False, now=None):
        """窓口（KnowledgeDesk・TicketDesk）を、その人として開く。now: 今の時刻を返す関数。"""
        from mikage.core.analysis_server import PlainRowFiles, _ask_directly
        from mikage.core.config import parse_config
        from mikage.core.dash_inputs.plain import PlainInputEnv
        if self._desks is None:
            config = self.settings()
            self._desks = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles()), parse_config(config)[0]
        env, parsed = self._desks
        return kind(env.client(), parsed, user, manager, PlainRowFiles(), {}, *([now] if now else []))


def people_service() -> dict:
    """利用者の表（模擬サーバーの --services に渡す定義）。"""
    from mikage.core.training.table_columns import COLUMNS
    return {"services": [{"name": "People", "layers": [{"id": 0, "name": "利用者", "fields": COLUMNS["TBL_USERS"],
                                                        "features": [{"attributes": {"USER_NAME": u, "RECORDER_NAME": n, "PRIMARY_TEAM": t}} for u, (n, t) in PEOPLE.items()]}]}]}


if __name__ == "__main__":  # people.json を書く: common.py <置く所>
    with open(sys.argv[1], "w", encoding="utf-8") as out:
        json.dump(people_service(), out, ensure_ascii=False)
