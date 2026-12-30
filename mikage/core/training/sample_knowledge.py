"""The practice's ナレッジ (core/knowledge): the four tables with a few articles about the sample's classes (all made up)."""
from __future__ import annotations

import json

from .table_columns import COLUMNS

DAY = 86_400_000
#: The settings' key of each table (core/knowledge/tables.TABLES), by its layer's number.
LAYERS = (("url", "TBL_KNOWLEDGE", "ナレッジの記事"), ("links", "TBL_KNOWLEDGE_LINK", "ナレッジの記事と分類"),
          ("figures", "TBL_KNOWLEDGE_FIGURE", "ナレッジの写真"), ("revisions", "TBL_KNOWLEDGE_REVISION", "ナレッジの版"))

#: (id, kind, title, summary, classes, days since, 見直しの間隔, text).
ARTICLES = (
    ("KN-SAMPLE01", "IDENTIFY", "コンテナ船と貨物船の見分け方", "甲板のクレーンの数と、荷の並び方で分ける。",
     ("船舶 > 貨物船 > コンテナ船", "船舶 > 貨物船"), 40, 0, """## 見る所

| 見る所 | コンテナ船 | 貨物船 |
| --- | --- | --- |
| 甲板 | 荷が格子に並ぶ | ハッチが 4〜6 個並ぶ |
| クレーン | ないことが多い | ハッチの間に立つ |
| 船橋 | 船尾か、船尾寄り | 船尾 |

## センサーごとの写り方

- 光学: 荷の色がばらばらに見える
- SAR: 荷の角が明るい点になり、格子に並ぶ

## 間違えやすいとき

:::warning
荷を降ろしたあとのコンテナ船は、甲板が平らに見える。ハッチが見えないときは、候補の種別にする。
:::
"""),
    ("KN-SAMPLE02", "IDENTIFY", "〇〇級の見分け方", "船尾の作業甲板と、右に寄った煙突が目印。", ("船舶 > 支援船 > 〇〇級",), 12, 0, """## 見る所

1. 船尾に平らな作業甲板がある（全長の 3 分の 1 ほど）
2. 煙突が右舷に寄っている
3. 船橋の前に、クレーンが 1 基ある

## 似た分類との違い

貨物船は船橋が船尾にある。〇〇級は船橋が前寄りにある。くわしくは [コンテナ船と貨物船の見分け方](knowledge:KN-SAMPLE01) も見る。
"""),
    ("KN-SAMPLE03", "METHOD", "SAR で船の向きを決める手順", "航跡、船橋の影、岸壁の順に見る。", ("船舶",), 90, 0, """## いつ使うか

SAR の画像で、船首と船尾の区別が付かないとき。

## 手順

1. 航跡があれば、航跡の反対側が船首
2. 船橋の影を見る。貨物船は船橋のある側が船尾
3. 岸壁では、隣の船の向きに合わせず、船ごとに決める

## 気をつけること

:::note
決められないときは、向きを空のままにする。推測では入れない。
:::
"""),
    ("KN-SAMPLE04", "CLASS_RULE", "分類を足すときの決まり", "足す前に、別名で済まないかを確かめる。", ("船舶",), 200, 12, """## 決まり

- 同じものの別の呼び名は、分類を足さずに **別名** に書く
- 状態（工事中、停泊中など）は分類にせず、活動で表す

## 例

| 書き方 | 良い・悪い |
| --- | --- |
| 貨物船 > コンテナ船 | 良い |
| 貨物船（停泊中） | 悪い。活動の「停泊」を使う |
"""),
)


def knowledge_layers(user: str, now: int, with_features: bool) -> list[dict]:
    """The layers of the service 「Knowledge」, by the order of LAYERS."""
    from ..knowledge.tables import TABLES
    from ..obs.api import default_class_id, path_of

    rows: dict[str, list[dict]] = {key: [] for key, _table, _name in LAYERS}

    def add(key: str, **values: object) -> None:
        rows[key].append({"attributes": {TABLES[key][r]: v for r, v in values.items()}})

    for i, kind, title, summary, classes, days, months, body in ARTICLES if with_features else ():
        at = now - days * DAY
        links = [{"kind": "CLASS", "id": default_class_id(path_of(c)), "name": c} for c in classes]
        content = {"kind": kind, "title": title, "summary": summary, "body": body.strip(), "reviewMonths": months, "by": user, "at": at, "revision": 1}
        rule = kind.endswith("_RULE")
        add("url", id=i, **content, manager=user if rule else None, firstBy=user, firstAt=at, reviewAt=at + round(months * 365.25 / 12) * DAY if months else None, archived=0)
        for n, link in enumerate(links):
            add("links", id=f"KL-{i[3:]}{n}", article=i, targetKind=link["kind"], target=link["id"], name=link["name"], order=n)
        add("revisions", id=f"KR-{i[3:]}", article=i, state="PUBLISHED", base=0, links=json.dumps(links, ensure_ascii=False), note="はじめの版", **content)
    return [{"id": n, "name": name, "fields": COLUMNS[table], "features": rows[key], **({"hasAttachments": True} if key == "figures" else {})}
            for n, (key, table, name) in enumerate(LAYERS)]


__all__ = ["ARTICLES", "LAYERS", "knowledge_layers"]
