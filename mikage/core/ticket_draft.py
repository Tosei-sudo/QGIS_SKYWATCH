"""
チケットの「文章から仮入力」 (tsudo 2026-12-28: 「チケットの発行時に、フリーテキストからタイトルや本文を仮入力できる？」「それがどの区分なのかも
見分けてくれると嬉しい」 → 「内容は元の文章のまま」): a mail, a chat or a memo made into the fields of 統合データ分析's 「新規チケット」, for the
person to look over before the ticket is made. Nothing is saved by it, and the text is kept nowhere (the audit log has no text either).

Two steps, each given only what it needs:

1. `draft` (POST `mikage/input/tickets/draft`; TicketDesk.draft): what the words themselves say, read by code at once, the generative AI
   not needed: the text without its greetings (内容), the subject or the first sentence (題名), the kind its words hint at, 「急ぎで」,
   「12/29 までに」, 「担当は木村さん」, a 部品 named, an error's code, a 機密区分 written (never guessed).
2. The model's part (POST `mikage/ticket-draft`; qgis_io/ticket_draft_io.py), when `textAssist.tasks.ticketDraft` has a model and the person
   uses the features: the model picks the kind among the project's (it cannot answer another) and writes a short title, which is taken
   only when its numbers and its English words are the text's.

Measured on the sarashina2.2 3B (2026-12-28, 69 texts of the three templates' projects): the kind 65 right (by the words alone 47), about
1 s after `prime`; the title about 5.5 s; the 部品 only 7 of 15, so the 部品 is read by its name alone. The text made into a list by the model changed a fact in one of six (「4 件直した」 →
「4 件発生」): the 内容 is the text as it was. Pure Python.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Callable, Collection, Iterable, Mapping, Optional, Sequence

from .text_assist import TICKET_PROMPT, Message, foreign_letters, foreign_numbers

if TYPE_CHECKING:
    from .classification import Classification, Marking

#: The task (core/text_assist.TASKS), and the audit log's kind and what (core/audit.py).
TASK = "ticketDraft"
AUDIT = ("chat", "ticketDraft")
#: The most of a text (characters): read by code, and sent to the model.
TEXT_MAX, MODEL_MAX = 15000, 1500
#: The most kinds a page may send, and the longest name of one.
MAX_KINDS, MAX_NAME = 60, 120
#: A title made of the first sentence, and the longest taken from the model.
SENTENCE_MAX, TITLE_MAX = 60, 60


class DraftError(Exception):
    """A request that cannot be answered (the reason, for the person)."""


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


# ---- the text without its greetings ----------------------------------------------------------------------------

_HEADER = re.compile(r"^\s*(差出人|送信者|From|送信日時|日時|Date|Sent|宛先|To|CC|Cc|件名|Subject|題名|タイトル)\s*[:：]\s*(.*)$", re.IGNORECASE)
_SUBJECT = {"件名", "subject", "題名", "タイトル"}
#: The lines at the top are a mail's only with one of these (「日時: 12/25 10 時ごろ」 alone is the matter itself).
_MAIL = _SUBJECT | {"差出人", "送信者", "from"}
_REPLY = re.compile(r"^(?:\s*(?:Re|Fw|Fwd|返信|転送)\s*[:：])+\s*", re.IGNORECASE)
_SIGNATURE = re.compile(r"^\s*[-_=*─━―ー－]{2,}\s*$")
_SENTENCE = re.compile(r"[^。！？!?\n]*[。！？!?]*\n?")

_HELLO = re.compile(r"(?:いつも|大変|たいへん|平素より|平素から|毎々)*(?:お世話に(?:なって(?:おり)?ます|なりました|なります)|おせわになって(?:おり)?ます"
                    r"|お疲れ(?:さま|様)(?:です|でございます|でした)?|おつかれ(?:さま|様)(?:です|でした)?|おはようございます|おはよう|こんにちは|こんばんは"
                    r"|(?:突然|夜分|朝早く|急)(?:の(?:ご連絡|連絡|メール))?(?:に|で)?(?:遅くに)?(?:すみません|すいません|申し訳(?:ありません|ございません)|失礼(?:いた|致)?します)"
                    r"|すみません|すいません|失礼(?:いた|致)?します)")
_THANKS = re.compile(r"(?:(?:お手数|お忙しいところ|ご多忙のところ)(?:です|を?おかけします|恐縮です|(?:大変)?(?:すみません|申し訳(?:ありません|ございません)))?(?:が|けど|けれど)?、?)?"
                     r"(?:以上、?)?(?:何卒|どうぞ|どうか)?(?:よろしく|宜しく)(?:お?(?:願い|ねがい)(?:(?:いた|致)?します|申し上げます)|です|どうぞ|ー)?"
                     r"|以上(?:です|になります|となります)?|敬具|草々|ありがとうございます|(?:ご確認の?ほど、?)(?:よろしく|宜しく)お願い(?:いた|致)?します")
_MATTER = r"件|不具合|要望|質問|依頼|お願い|報告|相談|エラー|確認|問題|連絡|こと|もの|状態|まま|ところ|画像|画面|記録|緊急|至急|急ぎ|予定|当番|担当|作業|会議|打ち合わせ|全員"
#: 「第2班の佐藤です」「佐藤と申します」 after a greeting: the writer. (「佐藤です」 alone is one only when 佐藤 is a known name: it may as well be
#: 「真っ白です」, and nothing of the matter may be left out.)
_NAME = re.compile(rf"(?!.*(?:{_MATTER}))(?:[^、。がはをにで]{{1,20}}(?:[班課係室局署隊組社]|(?<![全一外内上下])部)の?[^、。がはをにで]{{1,12}}(?:です|でございます)|[^、。がはをにで]{{1,24}}と(?:申し|言い|いい)ます)")
_IS = re.compile(r"(?:です|でございます|と申します|と言います|といいます)$")
#: What looks like it: no title of a ticket.
_SHORT = re.compile(rf"(?!.*(?:{_MATTER}))[^、。\d]{{1,8}}(?:です|でございます)")
#: A line of its own: who it is to.
_TO = re.compile(r"\S{1,20}(?:様|さん|殿|御中|各位|先生)|(?:皆様|皆さん|みなさん|各位|関係者各位)")


@dataclass(frozen=True)
class Cleaned:
    """A text as the 内容 takes it."""
    body: str
    #: The mail's subject ("": none).
    subject: str = ""
    #: What was left out, as written (told to the person).
    dropped: tuple[str, ...] = ()


def _bare(sentence: str) -> str:
    return re.sub(r"[\s　]+", "", _nfkc(sentence)).strip("。.!?、,…〜~ー")


def _mail_heads(lines: list[str]) -> tuple[str, list[str], list[str]]:
    """A mail's lines at the top read: (its subject, the other lines of them, what comes after)."""
    n = next((i for i, line in enumerate(lines) if line.strip() and not _HEADER.match(line)), len(lines))
    heads = [(m[1].lower(), m[2], m[0].strip()) for m in map(_HEADER.match, lines[:n]) if m]
    if not any(name in _MAIL for name, _value, _line in heads):
        return "", [], lines
    subject = next((_REPLY.sub("", value).strip() for name, value, _line in heads if name in _SUBJECT), "")
    return subject, [line for name, _value, line in heads if name not in _SUBJECT], lines[n:]


def _signed(lines: list[str]) -> tuple[list[str], str]:
    """The lines before a signature (a rule after 「よろしくお願いします」, 12 lines at the most), and the signature."""
    for i, line in enumerate(lines):
        if i and _SIGNATURE.match(line) and len(lines) - i <= 12 and any(_THANKS.fullmatch(_bare(s)) for s in lines[max(0, i - 3):i]):
            return lines[:i], " ".join(s.strip() for s in lines[i + 1:] if s.strip())
    return lines, ""


def _greeting_end(parts: list[str], names: Collection[str]) -> int:
    """How many sentences at the top are greetings, the writer's name after one, and who it is to."""
    greeted = False
    for i, part in enumerate(parts):
        said = _bare(part)
        hello = bool(_HELLO.fullmatch(said))
        named = greeted and (_NAME.fullmatch(said) or _IS.sub("", said) in names)
        if said and not hello and not named and not (_TO.fullmatch(said) and part.endswith("\n")):
            return i
        greeted = greeted or hello
    return len(parts)


def clean(text: str, names: Collection[str] = ()) -> Cleaned:
    """
    The text without a mail's headers, its greetings and the writer's name before the matter (`names`: those known), 「よろしくお願いします」 and
    the signature after it.
    """
    subject, heads, lines = _mail_heads(text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n"))
    lines, signature = _signed(lines)
    parts = [s for s in _SENTENCE.findall("\n".join(lines)) if s]
    first, last = _greeting_end(parts, names), len(parts)
    while first < last and (not (said := _bare(parts[last - 1])) or _THANKS.fullmatch(said)):
        last -= 1
    body = "".join(parts[first:last]).strip()
    if not body:  # (Nothing but greetings: as it was.)
        return Cleaned("\n".join(lines).strip(), subject)
    return Cleaned(body, subject, tuple(s for s in (*heads, *(p.strip() for p in (*parts[:first], *parts[last:]) if _bare(p)), signature) if s))


def first_sentence(body: str) -> str:
    """The first sentence that is not a name (「佐藤です。」), short enough for a title."""
    said = [x.strip() for x in _SENTENCE.findall(body) if x.strip(" 　\n。.-・*")]
    s = next((x for x in said if not _SHORT.fullmatch(_bare(x))), said[0] if said else "").rstrip("。. ")
    if len(s) <= SENTENCE_MAX:
        return s
    cut = s.rfind("、", 10, SENTENCE_MAX)
    return s[:cut] if cut > 0 else s[:SENTENCE_MAX - 1] + "…"


# ---- what the words say -----------------------------------------------------------------------------------------

_NOT = r"(?!\s*(?:は|では|じゃ|でな|でも?な))"
_URGENT = re.compile(rf"大至急|至急{_NOT}|緊急(?:で|です|対応|にお願い)|最優先で(?!は)|今すぐ|一刻も早く|(?<![a-z])asap(?![a-z])", re.IGNORECASE)
_HIGH = re.compile(rf"(?:お|大)?急ぎ{_NOT}(?:で|です|の|、|。|$)|急いで|早急に|早めに|(?:なるべく|できるだけ|出来るだけ)早く|優先して|優先度は?\s*[:：]?\s*高")
_LOW = re.compile(r"急ぎ(?:ません|では|じゃ|でな|でもな)|急ぎは?し(?:ません|ない)|急がな|急ぐ(?:もの|話|件)では|(?:至急|緊急)(?:では|じゃ)な|余裕が?(?:ある|あれば|できたら)|手が空い(?:た|てい)"
                  r"|(?:お)?時間の?(?:ある|あれば|できた)|いつでも(?:いい|良い|よい|結構|構)|優先度は?\s*[:：]?\s*低")


def priority_in(text: str) -> Optional[tuple[str, str]]:
    """The 優先度 a text names (URGENT, HIGH, LOW) and its words; None: none."""
    t = _nfkc(text)
    for value, words in (("LOW", _LOW), ("URGENT", _URGENT), ("HIGH", _HIGH)):
        if (m := words.search(t)) is not None:
            return value, m[0].strip("、。 ")
    return None


_MIKAGE_CODE = re.compile(r"(?<![A-Za-z0-9])E(\d{3})(?![0-9A-Za-z])")
_ORACLE_CODE = re.compile(r"ORA-\d{5}", re.IGNORECASE)


def error_code_in(text: str) -> str:
    """The code of an error written (E305 of core/errors.py, ORA-01438); "" without one."""
    from .errors import CODES

    t = _nfkc(text)
    return next((m[0] for m in _MIKAGE_CODE.finditer(t) if m[0] in CODES), "") or next((m[0].upper() for m in _ORACLE_CODE.finditer(t)), "")


_HONORIFIC = r"(?:さん|くん|君|氏|様|さま|班長|係長|課長|主任)"


def _called(name: str) -> tuple[str, ...]:
    """How a person's name is written: 「木村 太郎」 whole, together, and the family name."""
    words = _nfkc(name).split()
    return tuple(dict.fromkeys(w for w in (" ".join(words), "".join(words), words[0] if len(words) > 1 else "") if w))


def assignee_in(text: str, people: Mapping[str, str]) -> tuple[str, str, str]:
    """Who the text gives the work to (`people`: user name → name): (the user name, the words, why it could not be told)."""
    t = _nfkc(text)
    found: dict[str, dict[str, str]] = {}
    for user, name in people.items():
        for word in dict.fromkeys((*_called(name), user)):
            w = re.escape(word)
            m = (re.search(rf"担当(?:者|は|に|:|\s)*{w}(?:{_HONORIFIC}|[\s、。,.)）]|に|で|が|$)", t, re.IGNORECASE)
                 or re.search(rf"(?<![^\s、。「（(ぁ-ん]){w}\s*{_HONORIFIC}?\s*(?:が担当|に(?:担当|対応|作業)?(?:を)?(?:お願い|依頼|頼み|頼む|任せ|まかせ|割り当て))", t, re.IGNORECASE)
                 or re.search(rf"@{w}(?![A-Za-z0-9_.])", t, re.IGNORECASE))
            if m is not None:
                found.setdefault(word, {})[user] = m[0].strip(" 、。,.")
    if not found:
        return "", "", ""
    longest = max(found, key=len)  # (「木村 太郎」 rather than another 木村)
    if len(found[longest]) > 1:
        return "", "", f"担当の「{longest}」は {len(found[longest])} 人いるため未選択"
    user, words = next(iter(found[longest].items()))
    return user, words, ""


def _names_of(name: str) -> tuple[str, ...]:
    """A 部品's name and those in it (「撮像依頼・撮像計画」: 撮像依頼, 撮像計画)."""
    whole = re.sub(r"\s+", "", _nfkc(name)).lower()
    return tuple(dict.fromkeys(w for w in (whole, *re.split(r"[・/、,／]", whole)) if len(w) >= 2))


def part_in(text: str, parts: Iterable[tuple[str, str]]) -> Optional[tuple[str, str]]:
    """The one 部品 named in a text ([(ID, name)]) and the words; None: none, or two."""
    t = re.sub(r"\s+", "", _nfkc(text)).lower()
    found = [(i, max(said, key=len)) for i, name in parts if (said := [w for w in _names_of(name) if w in t])]
    # (A name inside another's: 「画像」 of 「画像カタログ」.)
    found = [(i, w) for i, w in found if not any(w != other and w in other for _, other in found)]
    return found[0] if len(found) == 1 else None


#: What a kind's name is about, and the words that hint at it, the surest first.
_KINDS: tuple[tuple[re.Pattern, re.Pattern], ...] = tuple((re.compile(a, re.IGNORECASE), re.compile(b, re.IGNORECASE)) for a, b in (
    (r"不具合|障害|バグ|故障|エラー|トラブル|bug", r"エラー|不具合|バグ|落ち(?:る|ます|た|ました)|固ま|フリーズ|真っ白|真っ黒|(?:出|映|動|開|保存でき|表示され)(?:なく|ない|ません|かな|けな|きません|ず)(?!て(?:も|よ))|消えて|おかし|壊れ"
     r"|失敗|効かな|反応(?:しな|が?な)|抜けて|ずれ(?:る|て)|残ったまま|ORA-\d|(?<![A-Za-z0-9])E\d{3}(?!\d)"),
    (r"要望|改善|機能|提案|リクエスト", r"ほし[いく]|欲し[いく]|できるように|出来るように|(?:して|で)(?:もらえる|いただける|もらえたら)と|あると(?:助|便利|うれし|嬉し)|(?<!し)たいです|要望|固定したい|追加したい|変えたい"),
    (r"質問|問い?合わ?せ|問合せ|相談|QA", r"教えて|でしょうか|(?:です|ます|ません)か(?:[。?]|$)|どうすれば|どこ(?:で|に)|違いは|[?]|聞かれた|問い合わせ"),
    (r"定例|定期", r"毎(?:日|朝|週|月|年|回)|定例|定期的"),
    (r"調整|会議|打ち?合わ?せ", r"調整|打ち?合わ?せ|日程|会議|すり合わせ"),
    # (Any request ends so: only where every kind of the project is one of these.)
    (r"作業|タスク|対応", r"(?:する|行う|入れる|直す|更新する|まとめる|終わらせる|付ける|作る)(?:。|$)"),
))


def kind_in(text: str, kinds: Sequence[tuple[str, str]]) -> Optional[tuple[str, str]]:
    """The kind ([(ID, name)]) the words hint at, and the words; None: nothing to go by."""
    t = _nfkc(text)
    for i, name in kinds:
        said = re.search(rf"(?:【|\[|種類は?\s*[:：]?\s*){re.escape(_nfkc(name))}(?:】|\]|[\s、。]|$)", t) or (re.search(re.escape(_nfkc(name)), t) if len(name) >= 5 else None)
        if said is not None:
            return i, said[0].strip("、。 ")
    plain = all(any(about.search(name) for about, _words in _KINDS) for _i, name in kinds)
    for about, words in _KINDS if plain else _KINDS[:-1]:
        kind = next((i for i, name in kinds if about.search(name)), None)
        if kind is not None and (m := words.search(t)) is not None:
            return kind, m[0].strip("、。 \n")
    return None


_BRACKET = re.compile(r"[【〔\[［（(《「][^【】〔〕\[\]［］（）()《》「」\n]{1,60}[】〕\]］）)》」]")
#: The names of levels that head any notice (【注意】必ず保存する): no 区分 in a bracket by themselves.
_HEADS_ANYTHING = frozenset({"注意", "重要", "公開", "取扱注意"})


def _bracketed(bracket: str, c: Classification) -> Optional[Marking]:
    """The 区分 a bracket says: as the settings mark it (【秘・営業】), or by the names themselves (【極秘・営業】)."""
    from .classification import Marking

    if (marked := c.of_mark(bracket)) is not None:
        return marked
    first, *kinds = (w.strip() for w in re.split(r"[・/／、]", _nfkc(bracket[1:-1])))
    level = next((x for x in c.levels if _nfkc(x.name).lower() == first.lower()), None)
    if level is None or bracket[0] not in "【〔[［" or (not kinds and first in _HEADS_ANYTHING):
        return None
    known = {_nfkc(w).lower(): x.value for x in c.categories for w in (x.name, x.mark) if w}
    if not all(k.lower() in known for k in kinds):
        return None
    return Marking(level, c.categories_of(",".join(known[k.lower()] for k in kinds)))


def level_in(text: str, c: Classification) -> tuple[Optional[Marking], str]:
    """
    The 機密区分 a text says it is of, and the words: a mark in a bracket (【秘・営業】), 「区分は秘密」, or a line of the name alone. A word
    met in a sentence (「注意してください」) is not one. The highest, when it says more than one.
    """
    from .classification import Marking

    found = [(level, m[0]) for m in _BRACKET.finditer(text) if (level := _bracketed(m[0], c)) is not None]
    by = {_nfkc(n).lower(): Marking(x) for x in c.levels for n in (x.name, x.code) if n}
    if by:
        known = "|".join(sorted(map(re.escape, by), key=len, reverse=True))
        for m in re.finditer(rf"(?:機密)?区分\s*(?:は|が|[:：])?\s*[「『【]?({known})(?=[」』】\s、。・でにとの]|$)|^[\s【「]*({known})[\s】」]*$", _nfkc(text), re.MULTILINE | re.IGNORECASE):
            found.append((by[(m[1] or m[2]).lower()], m[0].strip()))
    return max(found, key=lambda x: x[0].rank) if found else (None, "")


@dataclass
class Draft:
    """What was read: the ticket's items, from which words each, what was left out of the 内容, and what the person is to know."""
    set: dict[str, Any] = field(default_factory=dict)
    read: list[dict[str, str]] = field(default_factory=list)
    dropped: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)

    def put(self, name: str, value: Any, words: str) -> None:
        self.set[name] = value
        self.read.append({"field": name, "words": words[:60]})


def draft(text: str, today: date, kinds: Sequence[tuple[str, str]], parts: Sequence[tuple[str, str]], people: Mapping[str, str]) -> Draft:
    """The fields the words of a text say (the 機密区分 is TicketDesk.draft's: it has the settings). `due`: the day (2026-12-29)."""
    from .text_request import deadline_of

    text = text[:TEXT_MAX]
    if not text.strip():
        raise DraftError("文章が空")
    cleaned = clean(text, {word for name in people.values() for word in _called(name)})
    whole = f"{cleaned.subject}\n{cleaned.body}".strip()
    d = Draft(dropped=cleaned.dropped)
    d.put("title", (cleaned.subject or first_sentence(cleaned.body))[:255], "件名" if cleaned.subject else "最初の文")
    d.put("body", cleaned.body, "")
    if (kind := kind_in(whole, kinds)) is not None:
        d.put("kind", *kind)
    if (part := part_in(whole, parts)) is not None:
        d.put("part", *part)
    if (priority := priority_in(whole)) is not None:
        d.put("priority", *priority)
    if (due := deadline_of(whole, today)) is not None:
        d.put("due", due[0].isoformat(), due[1])
    user, words, why = assignee_in(whole, people)
    if user:
        d.put("assignee", user, words)
    elif why:
        d.notes.append(why)
    if code := error_code_in(whole):
        d.put("errorCode", code, code)
    return d


# ---- what the model is asked ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Ask:
    text: str
    #: The project's kinds (one or none: not asked).
    kinds: tuple[str, ...]
    #: Whether a title is asked for (not when the mail had a subject).
    title: bool = True
    #: The model is only made ready.
    prime: bool = False


def ask_of(body: Any) -> Ask:
    """The page's request, checked (DraftError when it cannot be read)."""
    if not isinstance(body, dict):
        raise DraftError("要求は読み込み不可（{text, kinds} の JSON で送る）")
    kinds, text = body.get("kinds", []), body.get("text", "")
    if not isinstance(kinds, list) or len(kinds) > MAX_KINDS or not all(isinstance(k, str) and 0 < len(k.strip()) <= MAX_NAME for k in kinds):
        raise DraftError(f"要求は読み込み不可（kinds は種類の名前 {MAX_KINDS} 個までの配列）")
    if not isinstance(text, str) or len(text) > TEXT_MAX * 2:
        raise DraftError("要求は読み込み不可（text は文字列）")
    prime = body.get("prime") is True
    if not text.strip() and not prime:
        raise DraftError("文章が空")
    return Ask(text.strip()[:MODEL_MAX], tuple(dict.fromkeys(k.strip() for k in kinds)), body.get("title") is not False, prime)


KIND_PROMPT = "チケットの種類を、候補の中から 1 つ選んでください。候補の名前だけを答えてください。"
#: Shown for the kinds of these names a project has (one of each kind of the templates; two of 不具合 and 質問 did no better).
KIND_EXAMPLES = (("画面が固まって操作できない。", "不具合"), ("一覧に並び替えの機能がほしい。", "要望"), ("この項目には何を入れればよいですか。", "質問"),
                 ("サーバーの証明書を更新する。", "作業"),
                 ("毎月 1 日に、先月の件数をまとめて報告する。", "定例"), ("来週の打ち合わせの時間をほかの班と決める。", "調整"),
                 ("ほかの課から、件数を教えてほしいと連絡があった。", "問い合わせ"),
                 ("画像を追加して、モデルを作り直す。", "モデルの学習"), ("岸壁の設備を船と間違えて検出する。", "誤検出の改善"),
                 ("枠の付け方がそろっていない画像を直す。", "教師データ"), ("新しいモデルの精度を前のものと比べる。", "評価"))
TITLE_EXAMPLES = (
    ("昨日から印刷すると地図の右側が切れてしまいます。A3 の横です。直していただけますか。", "A3 横の印刷で地図の右側が切れる"),
    ("検索の結果を日付の新しい順に並べたいです。今は古い順で、毎回いちばん下まで動かしています。", "検索結果を日付の新しい順に並べる"),
    ("チームの設定はどこで変えられますか？", "チームの設定を変える場所"),
)

#: pick(messages, begun, options, after): one of `options` (qgis_io/text_assist_io.py).
Pick = Callable[[Sequence[Message], Sequence[str], Sequence[str], str], str]


def _talk(told: str, head: str, examples: Iterable[tuple[str, str]], text: str) -> list[Message]:
    out: list[Message] = [{"role": "system", "content": told}]
    for asked, said in examples:
        out += [{"role": "user", "content": head + asked}, {"role": "assistant", "content": said}]
    return [*out, {"role": "user", "content": head + text}] if text else out


def kind_messages(ask: Ask) -> list[Message]:
    """What the model picks the kind from; without a text, what every ask of the project begins with."""
    return _talk(f"{KIND_PROMPT}\n候補: {'、'.join(ask.kinds)}", "文章: ", [e for e in KIND_EXAMPLES if e[1] in ask.kinds], ask.text)


def title_messages(prompt: str, ask: Ask) -> list[Message]:
    return _talk(prompt, "文章:\n", TITLE_EXAMPLES, ask.text)


def pick_kind(ask: Ask, pick: Pick) -> str:
    """The kind of the text ("": the project has not two)."""
    return pick(kind_messages(ask), (), ask.kinds, "") if len(ask.kinds) > 1 else ""


def title_of(raw: str, text: str) -> str:
    """The title the model wrote; "" when it is not one, or says a number or an English word the text does not."""
    line = next((s.strip() for s in raw.strip().splitlines() if s.strip()), "")
    line = re.sub(r"^(?:題名|タイトル|件名)\s*[:：]\s*", "", line).strip()
    if (m := re.fullmatch(r"[「『\"](.*)[」』\"]", line)) and not re.search(r"[「『」』\"]", m[1]):
        line = m[1].strip()
    line = line.rstrip("。. ")
    # (What it says of the asking is no title: 「（題名は文章の内容から判断できないため…）」.)
    if re.fullmatch(r"[（(].*[）)]", line) or any(w in line and w not in text for w in ("題名", "タイトル", "文章")):
        return ""
    # (The 3B likes to add its reading in a bracket: 「起動速度の改善について（以前よりも遅くなった）」.)
    if (m := re.fullmatch(r"(.{6,}?)\s*[（(][^（）()]*[）)]", line)) and line[m.end(1):].strip() not in text:
        line = m[1]
    if not 2 <= len(line) <= TITLE_MAX or foreign_numbers(text, line) or foreign_letters(text, line):
        return ""
    return line


def audit_detail(value: Optional[Mapping[str, Any]], model: str, seconds: float, refused: str = "") -> dict[str, Any]:
    """What the audit log keeps of an ask: not the text, nor the title made of it."""
    detail: dict[str, Any] = {"model": model, "seconds": round(seconds, 1)}
    if value is not None and value.get("kind"):
        detail["kind"] = value["kind"]
    if refused:
        detail["refused"] = refused
    return detail


def canned(answers: Mapping[str, Any]) -> Callable[[Any], dict]:
    """文章から仮入力 without a model (analysis_server's --ticket-draft, for the browser tests): {a word of the text: {kind, title}}."""
    def answer(body: Any) -> dict:
        ask = ask_of(body)
        if ask.prime:
            return {"ready": True}
        found = next((v for word, v in answers.items() if word in ask.text), {})
        if found.get("error"):
            raise DraftError(found["error"])
        kind = found.get("kind", "")
        return {"kind": kind if kind in ask.kinds else "", "title": found.get("title", "") if ask.title else ""}
    return answer


__all__ = ["AUDIT", "Ask", "Cleaned", "Draft", "DraftError", "TASK", "TICKET_PROMPT", "ask_of", "assignee_in", "audit_detail", "canned", "clean", "draft",
           "error_code_in", "first_sentence", "kind_in", "kind_messages", "level_in", "part_in", "pick_kind", "priority_in", "title_messages", "title_of"]
