"""ナレッジ's words: the four 種類 of an article and what each begins with (ひな形), and the states of its versions."""
from __future__ import annotations

from dataclasses import dataclass

#: KNOWLEDGE_KIND.
IDENTIFY, METHOD, CLASS_RULE, WORK_RULE = "IDENTIFY", "METHOD", "CLASS_RULE", "WORK_RULE"
#: STATE of TBL_KNOWLEDGE_REVISION: being written, waiting for a 管理人, sent back by one, published (it stays: the version).
DRAFT, WAITING, RETURNED, PUBLISHED = "DRAFT", "WAITING", "RETURNED", "PUBLISHED"
OPEN = (DRAFT, WAITING, RETURNED)
#: The 見直しの間隔 offered (months; 0: none).
REVIEW_MONTHS = (0, 3, 6, 12, 24)


@dataclass(frozen=True)
class Kind:
    code: str
    name: str
    about: str
    #: Published only when a 管理人 has approved it.
    rule: bool
    #: The 見直しの間隔 and the text a new one begins with.
    months: int
    template: str

    def value(self) -> dict:
        return {"id": self.code, "name": self.name, "about": self.about, "approval": self.rule, "reviewMonths": self.months, "template": self.template}


KINDS = {k.code: k for k in (
    Kind(IDENTIFY, "見分け方", "似た分類の比較、センサーごとの写り方、実例", False, 0, """## 見る所

| 見る所 | 分類 A | 分類 B |
| --- | --- | --- |
| 船尾 |  |  |
| 煙突 |  |  |
| 全長 |  |  |

## センサーごとの写り方

- 光学:
- SAR:

## 間違えやすいとき

:::warning
見えないときは、候補の種別にする。
:::

## 実例
"""),
    Kind(METHOD, "判読の要領", "並んだ艦の分け方、SAR での向きの決め方など", False, 0, """## いつ使うか

## 手順

1. 
2. 
3. 

## 気をつけること

## 実例
"""),
    Kind(CLASS_RULE, "分類のルール", "分類を足す基準、名前の付け方など", True, 12, """## 決まり

## 理由

## 例

| 書き方 | 良い・悪い |
| --- | --- |
|  |  |

## 迷ったとき
"""),
    Kind(WORK_RULE, "運用のルール", "確度の付け方、引き継ぎの決まりなど", True, 12, """## 決まり

## 理由

## 手順

1. 
2. 

## 迷ったとき
"""),
)}

__all__ = ["CLASS_RULE", "DRAFT", "IDENTIFY", "KINDS", "Kind", "METHOD", "OPEN", "PUBLISHED", "RETURNED", "REVIEW_MONTHS", "WAITING", "WORK_RULE"]
