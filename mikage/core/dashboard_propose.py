"""
ダッシュボードの「どう見せたい？」 (mikage-analysis, 2026-12-23; tsudo:
「こういう可視化をしたいってなったら一つのコンポーネントを提案してくれる」 →
「中身も仮に入れる」): what a person wants to see, said in words, is answered
with one part of 「パネルを追加」 (and two others it may have been), and with
what to put in it (the data, the column it is grouped by, the value …), filled
in for the person to look at before it is added.

The model writes nothing of its own: every answer is one of the names the page
sent (qgis_io/text_assist_io.py `pick`: the names' tokens walked, the most
likely one taken), so a part that does not exist, a column a table does not
have or an invented number cannot come back. The reason shown beside the part
is the part's own description, not the model's words. A small model is enough
for this (2026-12-23, 65 parts, 72 asks: Gemma 4 E4B 69, Ministral 3 3B 65
right; 「言葉で作る」, which writes SQL, needs about 9B).

What the model is told is read once and kept (the parts and the data, the same
for every ask of a page): then each ask reads only itself.

1. pick_parts: the question → the parts, best first ([] when the work of the
   dashboards has nothing for it: 「該当なし」).
2. fill: the part → its settings, one at a time, each asked only when it means
   something (まとめ方 for a date column, 値の列 when the value is not 件数 …).

Address: `/mikage/propose` POST JSON (core/analysis_server.py):

- {parts, data, prime: true} → {ready}: the lists read ahead, as the page's
  window opens (nothing waited for).
- {question, parts, data} → {picks: [names]}.
- {question, parts, data, part, among, fields} → {settings: {data?, group?,
  bin?, measure?, of?, split?, x?, y?, column?, choice?}}.
- {error: {code, message}} when it cannot.

`parts`: [{name, about}]; `data`: [{name, about, columns: [{name, kind}]}]
(kind: date, number, text or other); `fields`: [{id, kinds, options,
required}] (FIELDS; what is not required may be left out: 「なし」). Pure Python.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

#: The longest question (as 「言葉で作る」: a sentence).
MAX_QUESTION = 200
#: The most parts and data a page may send, and the columns of one data.
MAX_PARTS, MAX_DATA, MAX_COLUMNS = 120, 40, 60
#: The longest name and description of them (longer descriptions are cut).
MAX_NAME, MAX_ABOUT = 120, 120
#: How many of a data's columns are named in the list of the data (what tells 画像 with オフナディア角 from 観測記録).
LISTED_COLUMNS = 16
#: How many parts are answered (the first and two others).
CANDIDATES = 3
#: What the model answers when no part fits (offered with the parts, never shown as one).
NONE = "該当なし"
#: What a setting left out is called in the model's answer.
NOTHING = "なし"
#: The task (core/text_assist.TASKS) and the audit log's kind and what (core/audit.py).
TASK = "dashboardPart"
AUDIT = ("chat", "dashboardPart")

#: The date columns' まとめ方 and the values offered (the page knows them by these words: src/dash/propose.ts).
BINS = ("日ごと", "週ごと", "月ごと", "四半期ごと", "年ごと", "曜日", "時刻")
COUNT, DISTINCT = "件数", "種類の数"
MEASURES = (COUNT, DISTINCT, "合計", "平均", "中央値", "最大", "最小")
#: The kinds of column told apart (how each is said to the model).
KINDS = {"date": "日時", "number": "数", "text": "", "other": ""}
#: Each setting's name in the model's answer, in the order they are asked.
FIELDS = {"choice": "種類", "column": "列", "x": "横軸", "y": "縦軸", "group": "項目", "bin": "まとめ方", "measure": "値", "of": "値の列", "split": "色分け"}
#: The columns a setting may be when the page does not say.
FIELD_KINDS = {"column": ("text", "date", "number"), "x": ("number",), "y": ("number",), "group": ("text", "date"), "split": ("text",)}

#: What the model is told first (the task's `prompt` in the settings file replaces it).
PROMPT = (
    "あなたは衛星画像の判読システム「ミカゲ」のダッシュボードの係です。"
    "使う人の「こう見せたい」という頼みに、下の部品の一覧からいちばん合う部品を1つだけ選びます。"
    "そのあと「データ」「設定」を聞かれたら、その部品に入れるデータと列を選びます。"
)
RULE = ("決まり: 部品・データは一覧の名前だけで答える。説明は書かない。この仕事と関係のない頼みは「該当なし」。"
        "項目は「〜ごと」「〜別」の列（推移なら日時の列）。数えるだけなら値は「件数」。色分けは頼みにあるときだけ。")
ASK_DATA = "データは？"
ASK_SETTINGS = "設定は？"
#: Asks answered before the person's (the parts, data and columns in them are the standard ones).
EXAMPLES: tuple[tuple[str, ...], ...] = (
    ("チームごとの依頼の件数を比べたい", "棒グラフ", ASK_DATA, "撮像依頼",
     f"列: 名称・チーム・区分・状態・優先度（数）・開始（日時）・終了（日時）\n{ASK_SETTINGS}", '{"項目": "チーム", "値": "件数", "色分け": "なし"}'),
    ("直近7日の記録の件数だけ大きく", "数値"),
    ("月ごとの長さの平均を、種別で色分けして", "折れ線グラフ", ASK_DATA, "観測記録",
     f"列: 撮像日時（日時）・地名・種別・活動・長さ（数）・衛星\n{ASK_SETTINGS}",
     '{"項目": "撮像日時", "まとめ方": "月ごと", "値": "平均", "値の列": "長さ", "色分け": "種別"}'),
    ("明日の東京の電車の運行状況を出して", NONE),
)

Message = dict[str, str]
#: pick(messages, begun, options, after): the option the model finds the likeliest, its answer to `messages` begun with
#: the pieces `begun` (written before) and going on with the option and `after` ("" when the answer ends there).
Pick = Callable[[Sequence[Message], Sequence[str], Sequence[str], str], str]


class ProposeError(Exception):
    """A request that cannot be answered (the reason, for the person)."""


@dataclass(frozen=True)
class Column:
    name: str
    kind: str = "text"

    @property
    def said(self) -> str:
        return f"{self.name}（{KINDS[self.kind]}）" if KINDS[self.kind] else self.name


@dataclass(frozen=True)
class Data:
    name: str
    about: str = ""
    columns: tuple[Column, ...] = ()

    @property
    def said(self) -> str:
        """Its line in the list of the data: what a row is, and the first columns."""
        names = [c.name for c in self.columns[:LISTED_COLUMNS]] + (["…"] if len(self.columns) > LISTED_COLUMNS else [])
        return self.name + (f": {self.about}" if self.about else "") + (f"。列は {'・'.join(names)}" if names else "")


@dataclass(frozen=True)
class Field:
    """
    One setting the part has: the kinds of column it may be, or (choice) the
    names it may be; `required`: it cannot be left out (なし is not offered).
    """
    id: str
    kinds: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    required: bool = True


@dataclass(frozen=True)
class Ask:
    question: str
    parts: tuple[tuple[str, str], ...]
    data: tuple[Data, ...]
    #: The part whose settings are asked ("": which part is asked).
    part: str = ""
    #: The data the part can show (names; empty: the part takes none).
    among: tuple[str, ...] = ()
    fields: tuple[Field, ...] = ()
    #: The lists are only read ahead.
    prime: bool = False


def _words(value: Any, at: str, limit: int, cut: bool = False) -> str:
    if not isinstance(value, str):
        raise ProposeError(f"要求は読み込み不可（{at} は文字列）")
    text = " ".join(value.split())
    if len(text) > limit and not cut:
        raise ProposeError(f"要求は読み込み不可（{at} が {limit} 文字より長い）")
    return text[:limit]


def _list(value: Any, at: str, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise ProposeError(f"要求は読み込み不可（{at} は {limit} 個までの配列）")
    return value


def _names(names: Sequence[str], at: str) -> None:
    if not all(names) or len(set(names)) != len(names):
        raise ProposeError(f"要求は読み込み不可（{at} の名前が空か重複）")


def _data_of(value: Any) -> Data:
    if not isinstance(value, dict):
        raise ProposeError("要求は読み込み不可（data は {name, about, columns}）")
    columns = []
    for c in _list(value.get("columns", []), "columns", MAX_COLUMNS):
        if not isinstance(c, dict):
            raise ProposeError("要求は読み込み不可（columns は {name, kind}）")
        kind = c.get("kind", "text")
        columns.append(Column(_words(c.get("name"), "columns.name", MAX_NAME), kind if kind in KINDS else "other"))
    _names([c.name for c in columns], "columns")
    return Data(_words(value.get("name"), "data.name", MAX_NAME), _words(value.get("about", ""), "data.about", MAX_ABOUT, True), tuple(columns))


def _field_of(value: Any) -> Field:
    if not isinstance(value, dict) or value.get("id") not in FIELDS:
        raise ProposeError(f"要求は読み込み不可（fields の id は {'・'.join(FIELDS)}）")
    kinds = tuple(k for k in _list(value.get("kinds", []), "kinds", len(KINDS)) if k in KINDS)
    options = tuple(_words(o, "options", MAX_NAME) for o in _list(value.get("options", []), "options", MAX_COLUMNS))
    _names(options, "options")
    required = value.get("required")
    return Field(value["id"], kinds, options, required if isinstance(required, bool) else value["id"] != "split")


def ask_of(body: Any) -> Ask:
    """The page's request, checked (ProposeError when it cannot be read)."""
    if not isinstance(body, dict):
        raise ProposeError("要求は読み込み不可（{question, parts, data} の JSON で送る）")
    parts = []
    for p in _list(body.get("parts"), "parts", MAX_PARTS):
        if not isinstance(p, dict):
            raise ProposeError("要求は読み込み不可（parts は {name, about}）")
        parts.append((_words(p.get("name"), "parts.name", MAX_NAME), _words(p.get("about", ""), "parts.about", MAX_ABOUT, True)))
    _names([n for n, _ in parts], "parts")
    if not parts:
        raise ProposeError("要求は読み込み不可（parts が空）")
    data = tuple(_data_of(d) for d in _list(body.get("data", []), "data", MAX_DATA))
    _names([d.name for d in data], "data")
    prime = body.get("prime") is True
    question = _words(body.get("question", ""), "question", MAX_QUESTION * 10)
    if not question and not prime:
        raise ProposeError("頼みが空（どう見せたいかを言葉で書く）")
    if len(question) > MAX_QUESTION:
        raise ProposeError(f"頼みが長すぎる（{MAX_QUESTION} 文字まで）")
    part = _words(body.get("part", ""), "part", MAX_NAME)
    if part and part not in {n for n, _ in parts}:
        raise ProposeError(f"要求は読み込み不可（部品「{part}」は parts になし）")
    among = tuple(_words(n, "among", MAX_NAME) for n in _list(body.get("among", []), "among", MAX_DATA))
    if set(among) - {d.name for d in data}:
        raise ProposeError("要求は読み込み不可（among のデータは data になし）")
    fields = tuple(_field_of(f) for f in _list(body.get("fields", []), "fields", len(FIELDS)))
    _names([f.id for f in fields], "fields")
    return Ask(question, tuple(parts), data, part, among, fields, prime)


# ---- what the model is told -----------------------------------------------------------------------------

def messages_of(prompt: str, ask: Ask) -> list[Message]:
    """What every ask of the page begins with: the parts, the data, the rules and the examples (read once, then kept)."""
    lines = [prompt, "", "部品の一覧:", *(f"- {n}: {about}" if about else f"- {n}" for n, about in ask.parts if n != NONE),
             f"- {NONE}: 衛星画像の判読・撮像の仕事のデータでは作れない頼み"]
    if ask.data:
        lines += ["", "データの一覧:", *(f"- {d.said}" for d in ask.data)]
    messages: list[Message] = [{"role": "system", "content": "\n".join([*lines, "", RULE])}]
    for turns in EXAMPLES:
        messages += [{"role": "assistant" if i % 2 else "user", "content": t} for i, t in enumerate(turns)]
    return messages


def pick_parts(ask: Ask, prompt: str, pick: Pick, limit: int = CANDIDATES) -> list[str]:
    """The parts for the question, the likeliest first (at most `limit`); [] when none fits (該当なし)."""
    messages = [*messages_of(prompt, ask), {"role": "user", "content": ask.question}]
    left = [n for n, _ in ask.parts if n != NONE]
    found: list[str] = []
    while left and len(found) < limit:
        # (該当なし is only the first answer: the others are the next best parts.)
        name = _one(pick, messages, (), left if found else [*left, NONE], "")
        if name == NONE:
            return []
        found.append(name)
        left.remove(name)
    return found


def fill(ask: Ask, prompt: str, pick: Pick) -> dict[str, str]:
    """The part's settings (page's ids → names; those that mean nothing for what was chosen are left out)."""
    messages = [*messages_of(prompt, ask), {"role": "user", "content": ask.question}, {"role": "assistant", "content": ask.part}]
    out: dict[str, str] = {}
    columns: tuple[Column, ...] = ()
    told = ""
    if ask.among:
        messages.append({"role": "user", "content": ASK_DATA})
        out["data"] = _one(pick, messages, (), ask.among, "")
        messages.append({"role": "assistant", "content": out["data"]})
        columns = next(d.columns for d in ask.data if d.name == out["data"])
        told = "列: " + "・".join(c.said for c in columns) + "\n" if columns else ""
    messages.append({"role": "user", "content": told + ASK_SETTINGS})
    begun: list[str] = []
    asked = {f.id: f for f in ask.fields}
    for name, label in FIELDS.items():
        field = asked.get(name)
        options = _options(field, columns, out) if field is not None else []
        if not options:
            continue
        begun.append(("{" if not begun else ", ") + f'"{label}": "')
        value = _one(pick, messages, begun, options, '"')
        begun.append(value + '"')
        if value != NOTHING:
            out[name] = value
    return out


def _options(field: Field, columns: Sequence[Column], got: dict[str, str]) -> list[str]:
    """What the setting may be, after those already chosen ([]: it means nothing here, and is not asked)."""
    kind_of = {c.name: c.kind for c in columns}
    of_kind = [c.name for c in columns if c.kind in (field.kinds or FIELD_KINDS.get(field.id, ()))]
    if field.id == "choice":
        return list(field.options)
    if field.id == "bin":
        return list(BINS) if kind_of.get(got.get("group", "")) == "date" else []
    if field.id == "measure":
        numbers = any(c.kind == "number" for c in columns)
        return [m for m in MEASURES if numbers or m in (COUNT, DISTINCT)]
    if field.id == "of":
        measure = got.get("measure", COUNT)
        if measure == COUNT:
            return []
        if measure == DISTINCT:
            return [c.name for c in columns if c.kind == "text" and c.name != got.get("group")]
        return [c.name for c in columns if c.kind == "number"]
    taken = {"split": got.get("group"), "y": got.get("x")}.get(field.id)
    rest = [n for n in of_kind if n != taken]
    return [NOTHING, *rest] if rest and not field.required else rest


def _one(pick: Pick, messages: Sequence[Message], begun: Sequence[str], options: Sequence[str], after: str) -> str:
    """The model's choice (a single option is not asked)."""
    options = list(dict.fromkeys(options))
    if len(options) == 1:
        return options[0]
    value = pick(messages, tuple(begun), tuple(options), after)
    if value not in options:
        raise ProposeError("生成 AI の答えが一覧になし（もう一度）")
    return value


def answer(ask: Ask, prompt: str, pick: Pick) -> dict:
    """The page's answer: which parts, or the settings of one."""
    return {"settings": fill(ask, prompt, pick)} if ask.part else {"picks": pick_parts(ask, prompt, pick)}


def audit_detail(value: Optional[dict], ask: Ask, model: str, seconds: float, refused: str = "") -> dict:
    """What the audit log keeps of an ask (names of parts, data and columns: no rows are read)."""
    detail: dict = {"model": model, "seconds": round(seconds, 1)}
    if ask.part:
        detail["part"] = ask.part
    detail.update(value or {})
    if refused:
        detail["refused"] = refused
    return detail


def canned(answers: dict) -> Callable[[Any], dict]:
    """
    どう見せたい？ without a model (the tool's browser tests, analysis_server's
    --propose): each question's parts and settings from `answers` ({question:
    {picks: [names], settings: {part: {…}}}}), as they would come back.
    """
    def propose(body: Any) -> dict:
        ask = ask_of(body)
        if ask.prime:
            return {"ready": True}
        found = answers.get(ask.question)
        if not isinstance(found, dict):
            return {"settings": {}} if ask.part else {"picks": []}
        if ask.part:
            return {"settings": dict((found.get("settings") or {}).get(ask.part) or {})}
        known = {n for n, _ in ask.parts}
        return {"picks": [p for p in found.get("picks") or [] if p in known]}
    return propose
