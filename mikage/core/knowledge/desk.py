"""
ナレッジ's desk: everything the page (mikage/input/knowledge, core/dash_inputs/knowledge.py) and QGIS's 「見分け方」 ask for, as one
person (docs/features/knowledge.md has each method's values: a method takes the address's body or query as one dict and
returns its answer).

* What cannot be done now is a KnowledgeError (its text shown as it is); a server's refusal an EsriError.
* TBL_KNOWLEDGE has what is published. What is written stands in TBL_KNOWLEDGE_REVISION, one row for each person and article
  until it is published (then it stays there as that version).
* Two people writing one article: a save says the version it began with (`base`). When another has been published since, nothing
  is written and the answer says which (`conflict`), until it is sent again with `over`.
* ArcGIS edits a table at a time: the article first. When it was written but its links or version could not be, the answer says
  so (`note`) rather than failing.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import threading
import time
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from urllib.parse import quote as url_quote

from .. import classification
from ..dashboard_text import asked_id, new_id, plain_text, same_user, text_of
from ..esri import EsriClient, EsriError, UnreachableError
from ..sql import timestamp
from ..tickets.api import FILE_MAX, Files, load_people, People
from .classes import CLASS, Classes
from .find import fitting, uncovered
from .markdown import figures_of, with_example
from .store import Tables, links_of
from .words import DRAFT, KINDS, OPEN, PUBLISHED, RETURNED, REVIEW_MONTHS, WAITING

TABLE = "TBL_KNOWLEDGE"
HEADS = {"url": "KN-", "links": "KL-", "figures": "KF-", "revisions": "KR-"}
#: How long what is read together is kept (s): the people, the classification, the articles, the records counted.
PEOPLE_S, CLASSES_S, ARTICLES_S, COUNTS_S = 300, 300, 15, 600
#: The longest text of an article, the most links, and the days the records of 記事のない分類 are counted.
BODY_MAX, LINKS_MAX, COUNT_DAYS = 100_000, 100, 365
#: How long a decision on one's own version is told (days).
TOLD_DAYS = 14
DAY = 86_400_000
#: The pictures taken, by how their bytes begin (what every browser and Qt show, and an ArcGIS service takes as it is).
PICTURES = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"))
#: What a version says besides its state: compared to know a save sent again.
CONTENT = ("kind", "title", "summary", "body", "reviewMonths", "level")
#: One write at a time from this MIKAGE (the page's requests come in threads).
_writing = threading.RLock()


class KnowledgeError(ValueError):
    """What cannot be done now, told as it is (guidance: no code)."""


def _line(value: Any, most: int, label: str) -> str:
    text = " ".join(text_of(value).split()) if isinstance(value, str) else ""
    if len(text) > most:
        raise KnowledgeError(f"{label}は {most} 文字以内で入力（今は {len(text)} 文字）")
    return text


def _whole(value: Any) -> Optional[int]:
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _id(value: Any) -> str:
    text = text_of(value)
    return text if 0 < len(text) <= 64 and all(c.isalnum() or c in "-_" for c in text) else ""


def _specs(classes: Classes, links: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The 諸元 of what the links are about, those that have any."""
    return [{"id": x["id"], "name": x["name"], "specs": specs} for x in links if (specs := classes.specs(x))]


def is_rule(kind: str) -> bool:
    """Whether a 種類 is one a 管理人 approves."""
    return kind in KINDS and KINDS[kind].rule


def _same(row: Mapping[str, Any], given: Mapping[str, Any]) -> bool:
    return all((row.get(k) or "") == (given[k] or "") for k in CONTENT)


def article_value(r: Mapping[str, Any], links: Iterable[Mapping[str, Any]], body: bool = True) -> dict[str, Any]:
    out = {k: r.get(k) or "" for k in ("id", "kind", "title", "summary", "manager", "firstBy", "by", "checkedBy", "level")}
    out |= {k: r.get(k) for k in ("firstAt", "at", "reviewAt", "checkedAt")}
    out |= {"reviewMonths": r.get("reviewMonths") or 0, "revision": r.get("revision") or 0, "archived": bool(r.get("archived")), "links": list(links)}
    return {**out, "body": r.get("body") or ""} if body else out


def figure_value(r: Mapping[str, Any]) -> dict[str, Any]:
    return {**{k: r.get(k) or "" for k in ("id", "article", "file", "obs", "image", "satellite", "sensorType", "place", "kind", "by", "level")},
            "imageTime": r.get("imageTime"), "at": r.get("at")}


class KnowledgeDesk:
    """See the module's text. Off the main thread (it waits for the server)."""

    def __init__(self, client: EsriClient, config: Any, user: str, manager: bool = False, files: Optional[Files] = None,
                 kept: Optional[dict] = None, now: Optional[Callable[[], int]] = None):
        settings = getattr(config, "knowledge", None)
        if settings is None:
            raise KnowledgeError("設定ファイルにナレッジの表（knowledge）なし")
        if not (user or "").strip():
            raise KnowledgeError("ユーザー名が不明のため使用不可（管理者に連絡: editTracking.user）［E205］")
        self.client, self.config, self.user, self.manager, self.files = client, config, user.strip(), manager, files
        self.kept = kept if kept is not None else {}
        self.now = now or (lambda: int(time.time() * 1000))
        self.tables = Tables(client, settings)
        #: The tables written by the request (their URLs, for the page's panels on them), and what is told with the answer.
        self.written: list[str] = []
        self.notes: list[str] = []

    # ---- what is read together ---------------------------------------------------------------------

    def _kept(self, key: str, seconds: float, make: Callable[[], Any]) -> Any:
        key = f"{key}|{self.tables.url('url')}"
        old = self.kept.get(key)
        if old is not None and time.monotonic() - old[0] < seconds:
            return old[1]
        value = make()
        self.kept[key] = (time.monotonic(), value)
        return value

    def people(self) -> People:
        return self._kept(f"people|{self.user.upper()}", PEOPLE_S, lambda: load_people(self.client, self.config, self.user))

    def classes(self) -> Classes:
        """The classification of the first 保存先 that keeps one in a table (else as the settings file has it)."""
        def read() -> Classes:
            from ..obs.api import DataChanges, EsriTaxonomyStore, former_or_none, store_vocabulary

            stores = list(getattr(self.config, "observation_stores", None) or [])
            store = next((s for s in stores if s.taxonomy_table), None)
            vocabulary = store_vocabulary(store or (stores[0] if stores else None), self.config.observation_vocabulary)
            changes = getattr(self.config, "data_changes", None)
            if store is None:
                return Classes(vocabulary.taxonomy or [], vocabulary.spec_fields)
            table = EsriTaxonomyStore(store.taxonomy_table, self.client, f"{store.label}の分類の表", None, DataChanges(self.client, changes) if changes is not None else None)
            taxa = table.load()
            return Classes(vocabulary.taxonomy or [] if taxa is None else taxa, table.load_fields() or vocabulary.spec_fields, former_or_none(table))

        return self._kept("classes", CLASSES_S, read)

    def _all(self) -> dict[str, dict[str, Any]]:
        """Every article published (しまった ones too) by its id, without its text; `links` as shown."""
        def read() -> dict[str, dict[str, Any]]:
            links: dict[str, list] = {}
            for r in self.tables.rows("links"):
                links.setdefault(r["article"], []).append(r)
            out: dict[str, dict[str, Any]] = {}
            for r in self.tables.rows("url", but=("body",)):
                if r["id"]:
                    out.setdefault(r["id"], {**r, "links": self._links_shown(links.get(r["id"], []))})
            return out

        return self._kept("articles", ARTICLES_S, read)

    def _links_shown(self, rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        classes = self.classes()
        given = links_of([{"kind": r.get("targetKind"), "id": r.get("target"), "name": r.get("name")} for r in sorted(rows, key=lambda r: r["order"])])
        return [classes.link(x) for x in given]

    def forget(self) -> None:
        """The articles are read again the next time (written elsewhere: the page's desk keeps its own)."""
        self._forget()

    def _forget(self) -> None:
        self.kept.pop(f"articles|{self.tables.url('url')}", None)

    def _bodies(self, articles: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
        """The articles' texts by id: those of a version read before are kept, the others asked for (all at once when many)."""
        store: dict[str, tuple[int, str]] = self.kept.setdefault(f"bodies|{self.tables.url('url')}", {})
        missing = [i for i, r in articles.items() if store.get(i, (-1, ""))[0] != r["revision"]]
        if missing:
            whole = len(missing) > 200
            others = [r for r in self.tables.settings.tables["url"].fields if r not in ("id", "body", "revision")]
            rows = self.tables.rows("url", but=others) if whole else self.tables.found("url", "id", missing, others)
            store.update({r["id"]: (r["revision"], r["body"]) for r in rows})
        return {i: store.get(i, (0, ""))[1] for i in articles}

    def _write(self, key: str, **edits: Any) -> None:
        self.tables.write(key, **edits)
        if self.tables.url(key) not in self.written:
            self.written.append(self.tables.url(key))
        self._forget()

    def _after(self, what: str, work: Callable[[], None]) -> None:
        """A write that goes with one already done: its failure is told, not raised."""
        try:
            work()
        except EsriError as error:
            self.notes.append(f"保存済み。{what}のみ書き込みに失敗: {error}")

    def _answer(self, **values: Any) -> dict[str, Any]:
        return {**values, "wrote": list(self.written), **({"note": "。".join(dict.fromkeys(self.notes))} if self.notes else {})}

    # ---- who may what ------------------------------------------------------------------------------

    def _manages(self, article: Optional[Mapping[str, Any]]) -> bool:
        """管理人: the article's, and always those with the 担当 「管理者」."""
        return self.manager or (article is not None and same_user(article.get("manager") or "", self.user))

    def _needs(self, article: Optional[Mapping[str, Any]], kind: str) -> bool:
        """Whether a save of the article as `kind` waits for a 管理人 (a rule, or one made something else)."""
        return (is_rule(kind) or (article is not None and is_rule(article["kind"]))) and not self._manages(article)

    def _can(self, article: Mapping[str, Any]) -> dict[str, bool]:
        manages, rule = self._manages(article), is_rule(article["kind"])
        keeps = manages or (not rule and same_user(article.get("firstBy") or "", self.user))
        return {"publish": not self._needs(article, article["kind"]), "decide": manages, "archive": keeps, "manager": manages, "check": manages or not rule}

    def takes_example(self, article: Mapping[str, Any]) -> bool:
        """Whether 「実例に追加」 of this person's goes into an article (no server asked)."""
        return not article.get("archived") and (not is_rule(article["kind"]) or self._manages(article))

    def _keeps_level(self) -> bool:
        return bool(classification.current()) and self.tables["url"].has("securityLevel")

    # ---- reading -----------------------------------------------------------------------------------

    def home(self, _ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006 (read only)
        """What the page needs once."""
        try:
            people = self.people().with_users([u for a in self._all().values() for u in (a["manager"], a["firstBy"], a["by"])])
        except UnreachableError:
            raise
        except EsriError as error:  # (the settings have the tables' addresses, the service not the tables yet)
            raise KnowledgeError(f"ナレッジの表の取得に失敗（管理者に連絡: 表の公開と、設定ファイルの knowledge の URL）: {error}") from None
        return {
            "user": self.user, "manager": self.manager, "now": self.now(), "note": people.problem,
            "people": sorted(({"user": u, "name": n} for u, n in people.names.items()), key=lambda p: p["name"].casefold()),
            "kinds": [k.value() for k in KINDS.values()], "reviewMonths": list(REVIEW_MONTHS), "classes": self.classes().value(), "levels": self._keeps_level(),
            "attachments": self.files is not None and self.tables.attachments, "fileMax": FILE_MAX, "records": bool(getattr(self.config, "observation_stores", None)),
        }

    def list(self, _ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006 (read only)
        """Every article with its text (the page searches them itself), what one is writing, and what waits for one's approval."""
        found = self._all()
        bodies = self._bodies(found)
        t = self.tables
        states = f"{t.field('revisions', 'state')} IN ('{DRAFT}', '{WAITING}', '{RETURNED}')"
        rows = t.rows("revisions", f"{states} AND ({t.equals('revisions', 'state', WAITING)} OR {t.by('revisions', 'by', self.user)})", but=("body",))
        return {
            "now": self.now(),
            "articles": [article_value({**r, "body": bodies[i]}, r["links"]) for i, r in found.items()],
            "mine": [self._revision(r) for r in rows if same_user(r["by"], self.user)],
            "waiting": [self._revision(r) for r in rows if r["state"] == WAITING and not same_user(r["by"], self.user) and self._manages(found.get(r["article"]))],
        }

    def _revision(self, r: Mapping[str, Any]) -> dict[str, Any]:
        """A version for the page (its text only when it was read)."""
        classes = self.classes()
        out = {k: r.get(k) or "" for k in ("id", "article", "state", "kind", "title", "summary", "note", "by", "decidedBy", "decidedNote", "level")}
        out |= {"revision": r["revision"], "base": r["base"], "reviewMonths": r["reviewMonths"], "at": r["at"], "decidedAt": r["decidedAt"],
                "links": [classes.link(x) for x in r["links"]]}
        return {**out, "body": r["body"]} if "body" in r else out

    def _article(self, i: str) -> Optional[dict[str, Any]]:
        """An article as the table has it now (None: not published yet)."""
        rows = self.tables.rows("url", self.tables.equals("url", "id", i)) if i else []
        return rows[0] if rows else None

    def _known(self, given: Any) -> dict[str, Any]:
        article = self._article(_id(given))
        if article is None:
            raise KnowledgeError(f"記事なし（{_id(given) or 'ID なし'}）")
        return article

    def article(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: the article, its versions, pictures and 諸元, what one is writing of it and what waits. Not published yet: `article` None."""
        i = _id(ask.get("id"))
        row = self._article(i)
        versions = self.tables.rows("revisions", self.tables.equals("revisions", "article", i), but=("body",)) if i else []
        mine = next((r for r in versions if r["state"] in OPEN and same_user(r["by"], self.user)), None)
        waiting = [r for r in versions if r["state"] == WAITING and self._manages(row)]
        if row is None and mine is None and not waiting:
            raise KnowledgeError(f"記事なし（{i or 'ID なし'}）")
        links = self._links_shown(self.tables.rows("links", self.tables.equals("links", "article", i)))
        classes, bodies = self.classes(), {r["id"]: r for r in self.tables.found("revisions", "id", [r["id"] for r in ([mine] if mine else []) + waiting])}
        return {
            "article": article_value(row, links) if row is not None else None,
            "revisions": [self._revision(r) for r in sorted(versions, key=lambda r: -r["revision"]) if r["state"] == PUBLISHED],
            "mine": self._revision(bodies.get(mine["id"], mine)) if mine is not None else None,
            "waiting": [self._revision(bodies.get(r["id"], r)) for r in waiting],
            "figures": [figure_value(r) for r in self.tables.rows("figures", self.tables.equals("figures", "article", i))],
            "specs": _specs(classes, links),
            "can": self._can(row) if row is not None else {"publish": False, "decide": self.manager, "archive": False, "manager": False, "check": False},
        }

    def specs(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{links: [「CLASS:<分類 ID>」 or 「MEMBER:<個体の ID>」]}: today's 諸元 of what one is about to link: {specs} as `article` has them."""
        value, classes = ask.get("links"), self.classes()
        given = links_of([dict(zip(("kind", "id"), text_of(x).split(":", 1))) for x in (value if isinstance(value, (list, tuple)) else [value]) if x])
        return {"specs": _specs(classes, [classes.link(x) for x in given[:LINKS_MAX]])}

    def revision(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id} or {article, revision}: a version with its text."""
        t, i = self.tables, _id(ask.get("id"))
        n = _whole(ask.get("revision"))
        where = t.equals("revisions", "id", i) if i else f"{t.equals('revisions', 'article', _id(ask.get('article')))} AND {t.field('revisions', 'revision')} = {n or 0}"
        found = next((r for r in t.rows("revisions", where) if i or r["state"] == PUBLISHED), None)
        if found is None:
            raise KnowledgeError("版なし")
        if found["state"] != PUBLISHED and not same_user(found["by"], self.user) and not self._manages(self._article(found["article"])):
            raise KnowledgeError("公開前の版は、作成者と管理人のみに表示")
        return self._revision(found)

    def index(self) -> list[dict[str, Any]]:
        """The articles without their text, for find.fitting (QGIS's form asks it with each class chosen, no server between)."""
        return [article_value(r, r["links"], body=False) for r in self._all().values()]

    def read(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: an article published (a しまった one too) with its text, and its pictures: what QGIS's window shows of it."""
        i = _id(ask.get("id"))
        row = self._all().get(i)
        if row is None:
            self._forget()  # (published a moment ago)
            row = self._all().get(i)
        if row is None:
            raise KnowledgeError(f"記事なし（{i or 'ID なし'}）")
        return {"article": article_value({**row, "body": self._bodies({i: row})[i]}, row["links"]),
                "figures": [figure_value(r) for r in self.tables.rows("figures", self.tables.equals("figures", "article", i))]}

    def fitting(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{kind: one 種別 or several (候補の種別), member?: 個体 ID}: the articles to read for it, with their texts, the nearest first."""
        kinds = [text_of(k) for k in (ask["kind"] if isinstance(ask.get("kind"), (list, tuple)) else [ask.get("kind")])]
        found = self._all()
        hits = fitting(found.values(), self.classes(), [k for k in kinds if k][:10], _id(ask.get("member")))
        bodies = self._bodies({h["article"]: found[h["article"]] for h in hits})
        return {"articles": [{**article_value({**found[h["article"]], "body": bodies[h["article"]]}, found[h["article"]]["links"]), "why": h["why"], "about": h["name"]}
                             for h in hits]}

    def uncovered(self, _ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006 (read only)
        """記事のない分類, the most recorded first (find.uncovered)."""
        return {"days": COUNT_DAYS, "classes": uncovered(self._all().values(), self.classes(), self._kept("counts", COUNTS_S, self._counts))}

    def _counts(self) -> dict[str, int]:
        """How many records each 種別 has over the last COUNT_DAYS days (the server counts)."""
        from ..obs.api import kind_of, path_of

        stores = list(getattr(self.config, "observation_stores", None) or [])
        store = next((s for s in stores if s.taxonomy_table), stores[0] if stores else None)
        if store is None:
            return {}
        info, f = self.client.layer(store.url), store.fields
        since = timestamp(self.now() - COUNT_DAYS * DAY)
        day = next((f[r] for r in ("imageTime", "created") if f.get(r) in info.field_types), "")
        where = [f"({store.where})" if store.where else "", f"{f['deleted']} IS NULL" if f.get("deleted") in info.field_types else "", f"{day} >= {since}" if day else ""]
        stats = [{"statisticType": "count", "onStatisticField": info.object_id_field or f["kind"], "outStatisticFieldName": "RECORD_COUNT"}]
        answer = self.client.ask(f"{store.url}/query", {"where": " AND ".join(w for w in where if w) or "1=1", "groupByFieldsForStatistics": f["kind"],
                                                        "returnGeometry": "false", "outStatistics": json.dumps(stats)})
        out: dict[str, int] = {}
        for feature in answer.get("features") or []:
            a = {str(k).upper(): v for k, v in ((feature or {}).get("attributes") or {}).items()}
            kind = kind_of(path_of(text_of(a.get(f["kind"].upper()))))
            if kind:
                out[kind] = out.get(kind, 0) + (_whole(a.get("RECORD_COUNT")) or 0)
        return out

    def notices(self, _ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006 (read only)
        """
        What waits for one, made from the tables each time: versions to approve, one's own sent back or approved lately, and
        articles past their 見直しの時期 (its 管理人, without one who wrote it last). Each goes when it is done.
        """
        now, t = self.now(), self.tables
        own = t.by("revisions", "by", self.user)
        decided = f"{t.field('revisions', 'decidedAt')} >= {timestamp(now - TOLD_DAYS * DAY)}"
        rows = t.rows("revisions", f"{t.equals('revisions', 'state', WAITING)} OR ({own} AND ({t.equals('revisions', 'state', RETURNED)} OR {decided}))", but=("body",))
        # (Only the articles these are of and those past their time: everyone's QGIS asks, now and then.)
        waiting = [r for r in rows if r["state"] == WAITING and not same_user(r["by"], self.user)]
        found = {a["id"]: a for a in t.found("url", "id", (r["article"] for r in waiting), but=("body",))}
        due = t.rows("url", f"{t.field('url', 'reviewAt')} <= {timestamp(now)} AND ({t.by('url', 'manager', self.user)} OR {t.by('url', 'by', self.user)})",
                     but=("body",))
        items: list[dict[str, Any]] = []

        def add(kind: str, r: Mapping[str, Any], article: str, by: str, at: Any, text: str) -> None:
            items.append({"id": f"{kind}-{r['id']}-{at or 0}", "kind": kind, "article": article, "title": r["title"], "by": by, "at": at or 0, "text": text})

        for r in waiting:
            if self._manages(found.get(r["article"])):
                add("WAITING", r, r["article"], r["by"], r["at"], f"承認待ち: {r['note']}" if r["note"] else "承認待ち")
        for r in rows:
            if not same_user(r["by"], self.user):
                continue
            if r["state"] == RETURNED:
                add("RETURNED", r, r["article"], r["decidedBy"], r["decidedAt"], f"差し戻し: {r['decidedNote']}")
            elif r["state"] == PUBLISHED and not same_user(r["decidedBy"], self.user):
                add("APPROVED", r, r["article"], r["decidedBy"], r["decidedAt"], "承認されて公開")
        for a in due:
            if not a["archived"] and same_user(a["manager"] or a["by"], self.user):
                add("REVIEW", a, a["id"], "", a["reviewAt"], "見直しの時期")
        return {"items": sorted(items, key=lambda n: -n["at"]), "at": now}

    # ---- writing -----------------------------------------------------------------------------------

    def _given(self, body: Mapping[str, Any], article: Optional[Mapping[str, Any]], draft: bool = False) -> dict[str, Any]:
        """What a save or a draft says, put in order; a draft may still lack anything."""
        kind = text_of(body.get("kind"))
        if kind not in KINDS:
            raise KnowledgeError("記事の種類が不正")
        text = body.get("body") if isinstance(body.get("body"), str) else ""
        text = text.replace("\r\n", "\n").strip("\n")
        if len(text) > BODY_MAX:
            raise KnowledgeError(f"本文は {BODY_MAX:,} 文字以内（今は {len(text):,} 文字）")
        months = _whole(body.get("reviewMonths")) or 0
        level = text_of(body.get("level"))[:400]
        out = {"kind": kind, "title": _line(body.get("title"), 200, "題名"), "summary": _line(body.get("summary"), 400, "ひと目で"), "body": text,
               "reviewMonths": min(max(months, 0), 120), "level": level if self._keeps_level() else (article or {}).get("level") or "",
               "links": self._targets(body.get("links"), article)}
        if not draft:
            if not out["title"]:
                raise KnowledgeError("題名を入力")
            if not text.strip():
                raise KnowledgeError("本文を入力")
            out["level"] = self._floor(out["level"], text)
        return {k: plain_text(v) if isinstance(v, str) else v for k, v in out.items()}

    def _targets(self, value: Any, article: Optional[Mapping[str, Any]]) -> list[dict[str, str]]:
        """The classes and individuals it is about, by their names now; one deleted since only when the article had it."""
        classes, out = self.classes(), []
        for x in links_of(value)[:LINKS_MAX]:
            name = classes.name(x["kind"], x["id"])
            out.append({**x, "name": name or x["name"]})
        return out

    def _floor(self, level: str, text: str) -> str:
        """The 機密区分 an article is saved with: never below its pictures'."""
        ids = figures_of(text)
        if not self._keeps_level() or not ids:
            return level
        out = classification.raised(TABLE, level, *(r["level"] for r in self.tables.found("figures", "id", ids)))
        if out != level:
            self.notes.append(f"挿入した写真に合わせて、機密区分を「{classification.own(TABLE, out)}」に変更")
        return out

    def _own_row(self, article: str) -> Optional[dict[str, Any]]:
        """What one is writing of an article: at most one row."""
        t = self.tables
        return next((r for r in t.rows("revisions", f"{t.equals('revisions', 'article', article)} AND {t.by('revisions', 'by', self.user)}") if r["state"] in OPEN), None)

    def _put(self, row: Optional[Mapping[str, Any]], article: str, values: Mapping[str, Any]) -> str:
        """One's row of an article changed, or made; its id."""
        if row is not None:
            self._write("revisions", updates=[(row["oid"], values)])
            return row["id"]
        i = new_id(HEADS["revisions"])
        self._write("revisions", adds=[{"id": i, "article": article, "by": self.user, **values}])
        return i

    def draft(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id? (the article's; a new one's, made by the page), base, …}: kept as one goes on writing, seen by nobody else. {article, draft}."""
        with _writing:
            i = _id(body.get("id")) or new_id(HEADS["url"])
            row = self._own_row(i)
            if row is not None and row["state"] == WAITING:
                raise KnowledgeError("承認待ちの版は変更不可（取り下げると編集可能）")
            given = self._given(body, None, draft=True)
            now = self.now()
            state = row["state"] if row is not None else DRAFT  # (sent back: its reason stays in sight until it is sent again)
            values = {**given, "state": state, "revision": 0, "base": _whole(body.get("base")) or 0, "note": _line(body.get("note"), 400, "変更のひとこと"), "at": now}
            return self._answer(article=i, draft=self._put(row, i, values), at=now)

    def discard(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id (the article's)}: one's own draft thrown away."""
        with _writing:
            row = self._own_row(_id(body.get("id")))
            if row is not None and row["state"] == WAITING:
                raise KnowledgeError("承認待ちの版は破棄不可（先に取り下げ）")
            if row is not None:
                self._write("revisions", deletes=[row["oid"]])
            return self._answer()

    def withdraw(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id (the article's)}: one's version taken back from the 管理人, a draft again."""
        with _writing:
            row = self._own_row(_id(body.get("id")))
            if row is None or row["state"] == RETURNED:
                raise KnowledgeError("承認待ちの版なし（承認または差し戻し済み）")
            if row["state"] == WAITING:
                self._write("revisions", updates=[(row["oid"], {"state": DRAFT})])
            return self._answer()

    def save(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """
        {id?, base, kind, title, summary, body, links, reviewMonths, level, note, over?}: published, or sent to a 管理人.
        {state, article (its id), revision} or {conflict: {revision, by, at, note}}.
        """
        with _writing:
            i = _id(body.get("id")) or new_id(HEADS["url"])
            article, base = self._article(i), _whole(body.get("base")) or 0
            if article is not None and article["archived"]:
                raise KnowledgeError("保管した記事は変更不可（戻すと編集可能）")
            given, note = self._given(body, article), _line(body.get("note"), 400, "変更のひとこと")
            row = self._own_row(i)
            if row is not None and row["state"] == WAITING:
                if _same(row, given):  # (the same save again: its answer was lost)
                    return self._answer(state=WAITING, article=i, revision=row["base"])
                raise KnowledgeError("承認待ちの版あり（取り下げると編集可能）")
            clash = self._clash(article, base, body, given)
            if clash is not None:
                return clash
            if self._needs(article, given["kind"]):
                now = self.now()
                self._put(row, i, {**given, "state": WAITING, "revision": 0, "base": article["revision"] if article is not None else 0, "note": note, "at": now,
                                   "decidedBy": "", "decidedAt": None, "decidedNote": ""})
                return self._answer(state=WAITING, article=i, revision=article["revision"] if article is not None else 0)
            return self._publish(i, article, given, self.user, note, row)

    def _clash(self, article: Optional[Mapping[str, Any]], base: int, body: Mapping[str, Any], given: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
        """The answer when another version came between; None to go on."""
        now = article["revision"] if article is not None else 0
        if base == now or body.get("over") is True:
            return None
        assert article is not None or base
        if article is None:
            raise KnowledgeError("記事なし（表から削除済み）")
        if given is not None and now == base + 1 and same_user(article["by"], self.user) and _same(article, given):
            return self._answer(state=PUBLISHED, article=article["id"], revision=now)  # (the same save again: its answer was lost)
        t = self.tables
        last = next((r for r in t.rows("revisions", f"{t.equals('revisions', 'article', article['id'])} AND {t.field('revisions', 'revision')} = {now}", but=("body",))
                     if r["state"] == PUBLISHED), None)
        return self._answer(conflict={"article": article["id"], "revision": now, "by": article["by"], "at": article["at"], "note": last["note"] if last is not None else ""})

    def _publish(self, i: str, article: Optional[Mapping[str, Any]], given: Mapping[str, Any], author: str, note: str, row: Optional[Mapping[str, Any]],
                 decided: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        now, revision = self.now(), (article["revision"] if article is not None else 0) + 1
        content = {k: given[k] for k in CONTENT}
        values = {**content, "by": author, "at": now, "revision": revision, "reviewAt": self._later(now, given["reviewMonths"])}
        if article is not None:
            self._write("url", updates=[(article["oid"], values)])
        else:
            manager = self.user if is_rule(given["kind"]) else ""
            self._write("url", adds=[{**values, "id": i, "manager": manager, "firstBy": author, "firstAt": now, "archived": False}])
        self._after("分類とのつながり", lambda: self._link(i, given["links"]))
        version = {**content, "links": given["links"], "state": PUBLISHED, "revision": revision, "base": revision - 1, "note": note, "at": now, **(decided or {})}
        self._after("版の記録", lambda: self._write("revisions", updates=[(row["oid"], version)]) if row is not None
                    else self._write("revisions", adds=[{**version, "id": new_id(HEADS["revisions"]), "article": i, "by": author}]))
        return self._answer(state=PUBLISHED, article=i, revision=revision)

    def _link(self, i: str, links: Sequence[Mapping[str, str]]) -> None:
        """An article's rows of TBL_KNOWLEDGE_LINK made as given."""
        old = {(r["targetKind"], r["target"]): r for r in self.tables.rows("links", self.tables.equals("links", "article", i))}
        new = {(x["kind"], x["id"]): {"name": x["name"], "order": n} for n, x in enumerate(links)}
        adds = [{"id": new_id(HEADS["links"]), "article": i, "targetKind": k, "target": t, **v} for (k, t), v in new.items() if (k, t) not in old]
        updates = [(old[k]["oid"], v) for k, v in new.items() if k in old and (old[k]["name"], old[k]["order"]) != (v["name"], v["order"])]
        deletes = [r["oid"] for k, r in old.items() if k not in new]
        if adds or updates or deletes:
            self._write("links", adds=adds, updates=updates, deletes=deletes)

    @staticmethod
    def _later(now: int, months: int) -> Optional[int]:
        return now + round(months * 365.25 / 12) * DAY if months else None

    def decide(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id (the version's), action: "approve" | "return", note, over?}: a 管理人 publishes a version that waits, or sends it back with why."""
        with _writing:
            row = next(iter(self.tables.rows("revisions", self.tables.equals("revisions", "id", _id(body.get("id"))))), None)
            if row is None or row["state"] != WAITING:
                raise KnowledgeError("承認待ちの版なし（取り下げ済みか、他の管理人が処理済み）")
            article = self._article(row["article"])
            if not self._manages(article):
                raise KnowledgeError("承認できるのは、記事の管理人と、担当「管理者」の人のみ")
            note, now = _line(body.get("note"), 900, "理由"), self.now()
            decided = {"decidedBy": self.user, "decidedAt": now, "decidedNote": note}
            if body.get("action") == "return":
                if not note:
                    raise KnowledgeError("差し戻しの理由を入力")
                self._write("revisions", updates=[(row["oid"], {**decided, "state": RETURNED})])
                return self._answer(state=RETURNED, article=row["article"])
            if body.get("action") != "approve":
                raise KnowledgeError("承認か差し戻しを指定")
            clash = self._clash(article, row["base"], body)
            if clash is not None:
                return clash
            given = {**{k: row[k] for k in CONTENT}, "links": self._targets(row["links"], article), "level": self._floor(row["level"], row["body"])}
            return self._publish(row["article"], article, given, row["by"], row["note"], row, decided)

    def checked(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: 「確かめた」: still right as it is; the 見直しの時期 goes on from now."""
        with _writing:
            article = self._known(body.get("id"))
            if not self._can(article)["check"]:
                raise KnowledgeError("ルールを確認できるのは管理人のみ")
            now = self.now()
            values = {"checkedBy": self.user, "checkedAt": now, "reviewAt": self._later(now, article["reviewMonths"])}
            self._write("url", updates=[(article["oid"], values)])
            return self._answer(**values)

    def archive(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id, archived}: しまう (out of the lists and the form, still opened by its link) or 戻す."""
        with _writing:
            article = self._known(body.get("id"))
            if not self._can(article)["archive"]:
                raise KnowledgeError("保管できるのは、最初の作成者と管理人のみ" if not is_rule(article["kind"]) else "ルールを保管できるのは管理人のみ")
            self._write("url", updates=[(article["oid"], {"archived": body.get("archived") is not False})])
            return self._answer()

    def set_manager(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{id, user}: the article's 管理人 ("": only those with the 担当 「管理者」)."""
        with _writing:
            article = self._known(body.get("id"))
            if not self._manages(article):
                raise KnowledgeError("管理人を変更できるのは管理人のみ")
            given = text_of(body.get("user"))
            user = self.people().user(given) if given else ""
            if given and not user:
                raise KnowledgeError(f"利用者なし: {given}")
            self._write("url", updates=[(article["oid"], {"manager": user})])
            return self._answer(manager=user)

    # ---- pictures ----------------------------------------------------------------------------------

    def _with_files(self) -> Files:
        if self.files is None or not self.tables.attachments:
            raise KnowledgeError("写真は使用不可（管理者に連絡: ナレッジの写真の表で添付を有効に）")
        return self.files

    def figure(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a picture ({name, type, data: base64})."""
        files, i = self._with_files(), _id(ask.get("id"))
        #: (A picture never changes: where it is attached is asked once.)
        known: dict[str, tuple[int, int, str, str]] = self.kept.setdefault(f"figures|{self.tables.url('figures')}", {})
        if i not in known:
            row = next(iter(self.tables.rows("figures", self.tables.equals("figures", "id", i))), None) if i else None
            at = self._attached(row["oid"]) if row is not None else None
            if row is None or at is None:
                raise KnowledgeError("写真なし")
            known[i] = (row["oid"], *at)
        oid, attachment, name, kind = known[i]
        data = files.get(f"{self.tables.url('figures')}/{oid}/attachments/{url_quote(str(attachment))}")
        return {"name": name, "type": kind, "data": base64.b64encode(data).decode("ascii")}

    def _attached(self, oid: int) -> Optional[tuple[int, str, str]]:
        found = self.client.ask(f"{self.tables.url('figures')}/{oid}/attachments", {}).get("attachmentInfos") or []
        return next(((int(a["id"]), text_of(a.get("name")), text_of(a.get("contentType"))) for a in found if isinstance(a, dict) and _whole(a.get("id")) is not None), None)

    def figure_add(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """
        {article, id? (made by the page), name, data (base64) or bytes, and of a record's: obs, image, imageTime, satellite,
        sensorType, place, kind, level}: a picture kept with the article (its 説明 is in the text). {figure}.
        """
        files, article, i = self._with_files(), _id(body.get("article")), asked_id(body.get("id"), HEADS["figures"]) or new_id(HEADS["figures"])
        if not article:
            raise KnowledgeError("記事の ID なし")
        data, name = self._picture(body)
        with _writing:
            row = next(iter(self.tables.rows("figures", self.tables.equals("figures", "id", i))), None)
            if row is not None and self._attached(row["oid"]) is not None:
                return self._answer(figure=figure_value(row))  # (sent again: its answer was lost)
            if row is None:
                mark = classification.current().of_mark(name) if self._keeps_level() else None
                level = classification.raised(TABLE, text_of(body.get("level"))[:400], mark.value if mark is not None else "") if self._keeps_level() else ""
                values = {k: _line(body.get(k), 255, "写真の項目") for k in ("obs", "image", "satellite", "sensorType", "place")}
                self._write("figures", adds=[{**values, "id": i, "article": article, "file": name, "kind": _line(body.get("kind"), 500, "種別"), "level": level,
                                              "imageTime": _whole(body.get("imageTime")), "by": self.user, "at": self.now()}])
                row = next(iter(self.tables.rows("figures", self.tables.equals("figures", "id", i))), None)
            if row is None:
                raise KnowledgeError("写真の行の書き込みを確認不可（再度実行）")
            answer = files.post(f"{self.tables.url('figures')}/{row['oid']}/addAttachment", name, data).get("addAttachmentResult")
            if not isinstance(answer, dict) or not answer.get("success"):
                self._after("写真の行の削除", lambda: self._write("figures", deletes=[row["oid"]]))
                error = answer.get("error") if isinstance(answer, dict) else None
                why = text_of(error.get("description")) if isinstance(error, dict) else ""
                raise KnowledgeError(f"写真の保存をサーバーが拒否{f': {why}' if why else ''}")
        return self._answer(figure=figure_value(row))

    @staticmethod
    def _picture(body: Mapping[str, Any]) -> tuple[bytes, str]:
        data = body.get("bytes")
        if not isinstance(data, bytes):
            try:
                data = base64.b64decode(str(body.get("data") or ""), validate=True)
            except (binascii.Error, ValueError):
                raise KnowledgeError("写真の内容は読み込み不可") from None
        kind = next((k for head, k in PICTURES if data.startswith(head)), "")
        if not kind:
            raise KnowledgeError("写真は PNG・JPEG・GIF のみ")
        if len(data) > FILE_MAX:
            raise KnowledgeError(f"写真は 1 枚 {FILE_MAX // 1024 // 1024} MB まで")
        name = "".join("_" if c in '\\/:*?"<>|\r\n' else c for c in text_of(body.get("name")))[:180].strip()
        stem = name.rsplit(".", 1)[0] if "." in name else name
        return data, f"{stem or '写真'}.{kind}"

    def example(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{article, caption, and a picture as figure_add's}: 実例に追加: the picture put under 「実例」 of an article, as a version of its own."""
        article = self._known(body.get("article"))
        if article["archived"]:
            raise KnowledgeError("保管した記事は変更不可（戻すと編集可能）")
        if is_rule(article["kind"]) and not self._manages(article):
            raise KnowledgeError("ルールの記事には追加不可（管理人のみ）")
        figure = self.figure_add(body)["figure"]
        with _writing:
            article = self._known(article["id"])
            text = with_example(article["body"], figure["id"], plain_text(_line(body.get("caption"), 400, "説明") or figure["kind"] or "実例"))
            links = links_of([{"kind": r["targetKind"], "id": r["target"], "name": r["name"]} for r in self.tables.rows("links", self.tables.equals("links", "article", article["id"]))])
            given = {**{k: article[k] for k in CONTENT}, "body": text, "links": links, "level": self._floor(article["level"], text)}
            if text == article["body"]:
                return self._answer(state=PUBLISHED, article=article["id"], revision=article["revision"], figure=figure)
            return {**self._publish(article["id"], article, given, self.user, "実例を追加", None), "figure": figure}


__all__ = ["CLASS", "FILE_MAX", "KnowledgeDesk", "KnowledgeError", "article_value", "is_rule"]
