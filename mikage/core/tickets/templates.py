"""
What a new project starts with (tsudo 2026-12-27: 「開発管理以外にも業務管理やAI管理にも使えるような気がしてきた！」): the
states, kinds and parts of each template, changed freely afterwards. A state is of one class (未着手・進行中・完了),
which is what counts across projects. 「空」 has one state of each class, the least a project works with.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

#: The kinds of a row of TBL_TICKET_OPTION, and the classes of a state.
STATE, KIND, PART = "STATE", "KIND", "PART"
TODO, DOING, DONE = "TODO", "DOING", "DONE"
CLASSES = (TODO, DOING, DONE)
CLASS_NAMES = {TODO: "未着手", DOING: "進行中", DONE: "完了"}
COLORS = ("gray", "blue", "orange", "purple", "green", "red", "teal", "pink")


@dataclass(frozen=True)
class Choice:
    """A state, a kind or a part of a template."""
    type: str
    name: str
    color: str = "gray"
    state_class: str = ""
    #: The clocks of 目標の時間 stand still in it (保留).
    pauses: bool = False


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    about: str
    choices: tuple = ()


def _s(name: str, state_class: str, color: str, pauses: bool = False) -> Choice:
    return Choice(STATE, name, color, state_class, pauses)


def _k(name: str, color: str) -> Choice:
    return Choice(KIND, name, color)


def _p(name: str) -> Choice:
    return Choice(PART, name)


TEMPLATES: tuple[Template, ...] = (
    Template("DEV", "開発管理", "不具合・要望の受け付けから、修正・リリースまで", (
        _s("新規", TODO, "gray"), _s("受付済み", TODO, "blue"), _s("対応中", DOING, "orange"), _s("確認待ち", DOING, "purple"),
        _s("保留", DOING, "gray", True), _s("完了", DONE, "green"), _s("対応しない", DONE, "gray"),
        _k("不具合", "red"), _k("要望", "blue"), _k("質問", "teal"), _k("作業", "gray"),
        _p("QGIS の画面"), _p("統合データ分析"), _p("撮像依頼・撮像計画"), _p("観測記録"), _p("設定・配布"))),
    Template("WORK", "業務管理", "依頼の受け付けから、分担・確認・完了まで", (
        _s("依頼", TODO, "gray"), _s("作業中", DOING, "orange"), _s("上長確認", DOING, "purple"), _s("完了", DONE, "green"), _s("取りやめ", DONE, "gray"),
        _k("作業", "blue"), _k("定例", "teal"), _k("調整", "purple"), _k("問い合わせ", "orange"))),
    Template("AI", "AI 管理", "AI モデルの学習・評価・公開と、誤検出の改善", (
        _s("候補", TODO, "gray"), _s("データ準備", DOING, "blue"), _s("学習中", DOING, "orange"), _s("評価", DOING, "purple"), _s("公開", DONE, "green"),
        _s("見送り", DONE, "gray"),
        _k("モデルの学習", "purple"), _k("誤検出の改善", "red"), _k("教師データ", "blue"), _k("評価", "teal"))),
    Template("EMPTY", "空", "状態は「未着手」「進行中」「完了」の 3 つのみ。後から追加可能", (
        _s("未着手", TODO, "gray"), _s("進行中", DOING, "orange"), _s("完了", DONE, "green"), _k("作業", "blue"))),
)
BY_ID = {t.id: t for t in TEMPLATES}


def template_of(value: Any) -> Template:
    """The template of an id (「空」 for one not known)."""
    return BY_ID.get(str(value or "").strip().upper()) or BY_ID["EMPTY"]


def color_of(value: Any, default: str = "gray") -> str:
    return value if value in COLORS else default


def class_of(value: Any) -> Optional[str]:
    text = str(value or "").strip().upper()
    return text if text in CLASSES else None


__all__ = ["BY_ID", "CLASSES", "CLASS_NAMES", "COLORS", "Choice", "DOING", "DONE", "KIND", "PART", "STATE", "TEMPLATES", "TODO", "Template", "class_of",
           "color_of", "template_of"]
