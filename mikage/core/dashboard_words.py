"""
ダッシュボードの「言葉で作る」 (mikage-analysis, 2026-12-19): a panel's 問い
asked in words. The page sends the words (and, once more, an SQL it could not
run with its error); 「ミカゲと話す」's model (core/data_chat.py: the same
instructions, tables, values and examples, no earlier questions) writes one
SELECT; code checks it (one SELECT, the tables offered), puts the tables'
read conditions in it (the records deleted left out) and makes PLACE_NAME a
join. The page gets it back, runs it itself (its tables have the same names,
TBL_…) and chooses how it is shown. Nothing is read here: what the model is
told is what 「ミカゲと話す」 tells it (columns and the values named, no rows).

Address: `/<token>/mikage/words` POST JSON {question, written?, error?} →
{sql, written, title} or {error: {code, message}} (core/analysis_server.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from . import data_chat as dc

#: The longest words (a panel's question is a sentence).
MAX_QUESTION = 200
#: The longest SQL sent back with its error.
MAX_SQL = 8000
#: The error kept of an SQL the page could not run.
MAX_ERROR = 400
#: Told after the words: a panel shows a table counted (「ミカゲと話す」's model lists rows otherwise).
PANEL_NOTE = "（ダッシュボードのパネルにする。集計した表で答える。日ごと・月ごとの推移は日付の列を 1 列目にして古い順）"
#: The longest title made from the words.
MAX_TITLE = 40
#: The audit log's kind and what (core/audit.py).
AUDIT = ("chat", "dashboard")

# 「…を棒グラフで見せて」「…を地図に」: how it is shown, said at the end (the title leaves it out; the page reads it).
_SHOWN = r"(?:(?:円|棒|折れ線|面|帯|積み上げ)?グラフ|地図|表|一覧|数値|メーター|ヒートマップ|カレンダー)"
_ENDING = re.compile(
    r"(?:(?:を|で|は)?(?:" + _SHOWN + r"(?:に|で|として)?)?(?:見せて|表示して|出して|教えて|示して|描いて|作って|並べて|して|ほしい|欲しい)"
    r"(?:ください|下さい|くれる|ほしい)?|(?:を|で)" + _SHOWN + r"(?:に|で)?)$")


class WordsError(Exception):
    """Words that make no panel (the reason, for the person)."""


@dataclass(frozen=True)
class WordsAsk:
    """What the page asked: the words, and an SQL it could not run with its error (one try more)."""
    question: str
    written: str = ""
    error: str = ""


def ask_of(body: Any) -> WordsAsk:
    """The page's request, checked (WordsError when it cannot be read)."""
    if not isinstance(body, dict):
        raise WordsError("要求は読み込み不可（{question} の JSON で送る）")
    question, written, error = body.get("question"), body.get("written") or "", body.get("error") or ""
    if not isinstance(question, str) or not isinstance(written, str) or not isinstance(error, str):
        raise WordsError("要求は読み込み不可（question・written・error は文字列）")
    question = " ".join(question.split())
    if not question:
        raise WordsError("問いが空（作りたいパネルを言葉で書く）")
    if len(question) > MAX_QUESTION:
        raise WordsError(f"問いが長すぎる（{MAX_QUESTION} 文字まで）")
    if len(written) > MAX_SQL:
        raise WordsError(f"SQL が長すぎる（{MAX_SQL} 文字まで）")
    if bool(written.strip()) != bool(error.strip()):
        raise WordsError("直す SQL とそのエラーは 2 つそろえて送る")
    return WordsAsk(question, written.strip(), " ".join(error.split())[:MAX_ERROR])


def messages_of(task: Any, schema: dc.Schema, periods: dc.Periods, ask: WordsAsk,
                values: Optional[dict] = None) -> list:
    """「ミカゲと話す」's conversation for the words (no earlier questions), told the page's error when it is asked again."""
    messages = dc.sql_messages(task, schema, periods, f"{ask.question}\n{PANEL_NOTE}", (), values)
    if ask.written:
        messages = dc.retry_messages(messages, ask.written, ask.error)
    return messages


def panel_of(raw: str, schema: dc.Schema, ask: WordsAsk) -> dict:
    """
    The page's answer from what the model wrote: {sql (to run), written (the
    model's), title}. WordsError when it wrote none (「NG: …」); dc.ChatError
    when the SQL is refused (asked again once, with the reason).
    """
    sql, why = dc.sql_of(raw)
    if sql is None:
        raise WordsError(f"この問いには表からの回答不可（生成 AI: {why or (raw or '').strip()[:80] or '答えなし'}）")
    dc.check_sql(sql, schema.names)
    ran = dc.expand_place(dc.with_conditions(sql, schema), schema)
    return {"sql": ran, "written": sql, "title": title_of(ask.question)}


def title_of(question: str) -> str:
    """The panel's title: the words without how they ask (「…を棒グラフで見せて」「…は？」), at most MAX_TITLE."""
    t = " ".join(question.split()).rstrip("？?。．.！! 　")
    short = _ENDING.sub("", t).rstrip("をはでのにが、， 　")
    t = short or t
    return t if len(t) <= MAX_TITLE else t[:MAX_TITLE - 1] + "…"


def audit_detail(value: Optional[dict], model: str, seconds: float, refused: str = "", retried: bool = False) -> dict:
    """What the audit log keeps of an ask (never what the rows hold: none are read here)."""
    detail: dict = {"sql": (value or {}).get("sql", ""), "model": model, "seconds": round(seconds, 1)}
    if retried:
        detail["retried"] = True
    if refused:
        detail["refused"] = refused
    return detail


def canned(answers: dict) -> Callable[[Any], dict]:
    """
    言葉で作る without a model (the tool's browser tests, analysis_server's
    --words): each question's SQL from `answers` ({question: sql}, or
    {question: [sql, sql asked again with its error]}), as it would come back.
    """
    def words(body: Any) -> dict:
        ask = ask_of(body)
        found = answers.get(ask.question)
        if isinstance(found, list):
            found = found[1 if ask.written and len(found) > 1 else 0]
        if not isinstance(found, str):
            raise WordsError("この問いには表からの回答不可（生成 AI: 答えなし）")
        return {"sql": found, "written": found, "title": title_of(ask.question)}
    return words
