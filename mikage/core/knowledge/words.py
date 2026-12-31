"""ナレッジ's words: the four 種類 of an article and what each begins with (ひな形), and the states of its versions."""
from __future__ import annotations

import re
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
    Kind(CLASS_RULE, "分類のルール", "分類を追加する基準、名前の付け方など", True, 12, """## 決まり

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

#: An article named in another text (a 指摘, a 備考): 「題名（KN-7Q3KD9XM）」.
_CITED = re.compile(r"(?<![0-9A-Za-z-])KN-[0-9A-Z]{4,60}(?![0-9A-Za-z-])")


def citation(title: str, article: str) -> str:
    return f"{title}（{article}）"


def cited(text: str) -> list[str]:
    """The IDs of the articles a text cites, each once."""
    return list(dict.fromkeys(_CITED.findall(text or "")))


__all__ = ["CLASS_RULE", "DRAFT", "IDENTIFY", "KINDS", "Kind", "METHOD", "OPEN", "PUBLISHED", "RETURNED", "REVIEW_MONTHS", "WAITING", "WORK_RULE",
           "citation", "cited"]
