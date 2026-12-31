"""
What the page 「新しく増えた項目」 asks (docs/features/data-management.md 「新しく増えた項目」, tsudo 2026-12-31): the classes, 活動 and individuals nobody of the
role has looked at yet, who added each and what it is used for; one left as it is (「このまま」), and put back (「未確認に戻す」).

New is told by ID, not by date, so a class renamed or moved is not new again. Known is

* what there was when the page was begun: kept by ID, as the items of a `REVIEW_START`;
* what was looked at since: a `REVIEW_KEEP` each;
* what someone of the role chose on another page of 「データ管理」: what a merge was made into, a class a change made (its detail's `made`).

A 活動 has no ID: the 分類 ID of its 大分類 and the word stand for one. Nobody is written as having added it either: who recorded it first is taken.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from .. import audit
from ..dashboard_text import new_id, text_of
from ..esri import EsriClient, EsriError
from ..named_areas import settings_for
from ..obs.api import (
    ACTIVITY_MERGE, CHANGE_DONE, CHANGE_RUNNING, CHANGE_UNDONE, CLASS_MERGE, MEMBER_MERGE, REVIEW_KEEP, REVIEW_START, ClassIndex, individuals_of, kind_of, large_class,
    path_of, within,
)
from ..users import load_users
from . import lists
from .check_desk import CheckError
from .plans import Here
from .records import Managed, Records

CLASS, MEMBER, WORD = "class", "member", "word"
TYPES = (CLASS, MEMBER, WORD)
#: What each kind of merge makes one of.
MERGED = {CLASS_MERGE: CLASS, MEMBER_MERGE: MEMBER, ACTIVITY_MERGE: WORD}
#: How far back what was added may be new when the page is begun (days; 0: what is added from now on).
DAYS = (0, 30, 90)
DAY_MS = 86_400_000
#: The most looked at in one request, the words asked for at a time, the last records shown.
MOST, WORDS, LATEST = 1000, 100, 3

#: (its type, its id)
Key = tuple[str, str]


@dataclass(frozen=True)
class Item:
    """A class, an individual or a 活動 there is now."""
    type: str
    id: str
    name: str
    #: The class above a class, an individual's class, a 活動's 大分類.
    kind: str = ""
    #: A 活動 no class names: it was typed by hand.
    typed: bool = False
    #: Who added it (a user name; of a 活動, the 記録者 of its first record) and when (ms; 0: not known).
    by: str = ""
    at: int = 0

    @property
    def key(self) -> Key:
        return self.type, self.id

    @property
    def called(self) -> str:
        return kind_of([*path_of(self.kind), self.name]) if self.type == CLASS else f"{self.name}（{self.kind}）"


@dataclass(frozen=True)
class Verdict:
    """What was decided of an item: `how` (keep, merge, made; "": put back), who and when."""
    how: str
    by: str = ""
    at: int = 0


class Now:
    """What there is now."""

    def __init__(self, here: Here):
        self.here, self.index = here, ClassIndex(here.taxa, here.former)
        #: Why the 活動 of the records are not all there.
        self.why = ""

    # ---- a 活動's id ----

    def word_id(self, root: str, word: str) -> str:
        return f"{self.index.class_id(root) or root}|{word}"

    def root(self, word_id: str) -> tuple[str, str]:
        """A 活動's 大分類 as it is called now, and the word."""
        root, _, word = word_id.partition("|")
        return large_class(self.index.of_id(root) or root), word

    def key(self, type_: str, id_: str) -> Key:
        """An item's as it is now: a 大分類 merged into another since takes its 活動 along."""
        return (type_, self.word_id(*self.root(id_))) if type_ == WORD and not id_.startswith("|") else (type_, id_)

    # ---- the items ----

    def named(self) -> Iterator[Item]:
        """The classes and the individuals that have a row."""
        classes, members = self.here.managed.taxonomy.added()
        for t in self.here.taxa:
            by, at = classes.get(kind_of(t.path), ("", 0))
            yield Item(CLASS, t.id or "", t.path[-1], kind_of(t.path[:-1]), by=by, at=at)
        for x in individuals_of(self.here.taxa, self.here.kept_members):
            by, at = members.get(x.id, ("", 0))
            yield Item(MEMBER, x.id, x.name, x.kind, by=by, at=at)

    def words(self) -> Iterator[Item]:
        """The 活動 of each 大分類, those MIKAGE offers by the settings file and the former names of others left out."""
        found = lists.activities(self.here)
        self.why = found["why"]
        for a in found["activities"]:
            if a["root"] and not a["settings"] and self.index.activity(a["word"], a["root"]) == a["word"]:
                yield Item(WORD, self.word_id(a["root"], a["word"]), a["word"], a["root"], typed=not a["classes"])

    def items(self) -> dict[Key, Item]:
        return {i.key: i for i in (*self.named(), *self.words())}

    def first_said(self, words: Optional[Sequence[str]] = None) -> dict[str, tuple[str, int]]:
        """{a 活動's id: (who recorded it first, when)} (`words`: of these only)."""
        out: dict[str, tuple[str, int]] = {}
        parts = [None] if words is None else [words[i:i + WORDS] for i in range(0, len(words), WORDS)]
        for records in self.here.managed.records:
            for part in parts:
                more = records.where_of(activity=part) if part is not None else ""
                for (kind, class_id, word, by), _n, at in records.added_up(("kind", "classId", "activity", "recordedBy"), more, ("min", "created")):
                    i = self.word_id(large_class(self.index.kind(kind, class_id)), word)
                    if at and word and (i not in out or at < out[i][1]):
                        out[i] = by, at
        return out

    def dated(self, items: Iterable[Item], every: bool = False) -> list[Item]:
        """With who recorded each 活動 first, and when (`every`: of all of them)."""
        items = list(items)
        words = sorted({i.name for i in items if i.type == WORD})
        first = self.first_said(None if every else words) if words else {}
        return [replace(i, by=first[i.id][0], at=first[i.id][1]) if i.type == WORD and i.id in first else i for i in items]


class Review:
    """Since when the page is used, what there was then, and what was decided since."""

    def __init__(self, managed: Managed, kept: dict):
        self.changes, self.kept = managed.changes, kept
        f = self.changes.settings.tables["url"].fields
        rows = self.changes.changes(f"{f['kind']} IN ('{REVIEW_START}', '{REVIEW_KEEP}')", ())
        #: The one it was begun with (two at the same moment: the first).
        self.start = next((r for r in rows if r["kind"] == REVIEW_START), None)
        self.rows = [r for r in rows if r["kind"] == REVIEW_KEEP]

    @staticmethod
    def key(row: Mapping[str, Any], now: Now) -> Key:
        """The item a REVIEW_KEEP is about."""
        return now.key(text_of(row["detail"].get("type")), text_of(row["detail"].get("id")))

    def known(self, now: Now) -> set[Key]:
        """What there was when it was begun (read once: it does not change)."""
        begun = self.kept.get("news")
        if begun is None or begun[0] != self.start["id"]:
            begun = self.kept["news"] = (self.start["id"], [(i["table"], key) for i in self.changes.items(self.start["id"]) for key in i["values"]])
        return {now.key(*key) for key in begun[1]}

    def decided(self, now: Now) -> dict[Key, Verdict]:
        """The last that was decided of each item."""
        said: list[tuple[Key, Verdict]] = []
        for r in self.rows:
            back = r["state"] == CHANGE_UNDONE
            said.append((self.key(r, now), Verdict("", r["undoneBy"], r["undoneAt"] or 0) if back else Verdict("keep", r["by"], r["at"] or 0)))
        oid = self.changes.table("url").info.object_id_field
        state = self.changes.settings.tables["url"].fields["state"]
        for c in self.changes.changes(f"{oid} > {self.start['oid']} AND {state} IN ('{CHANGE_DONE}', '{CHANGE_RUNNING}') AND {self.changes.of_data}", ("names",)):
            said += [(key, Verdict(how, c["by"], c["at"] or 0)) for key, how in _chosen(c, now)]
        out: dict[Key, Verdict] = {}
        for key, verdict in sorted(said, key=lambda s: s[1].at):  # (In the order they were added where two are of one moment.)
            out[key] = verdict
        return out


def _chosen(change: Mapping[str, Any], now: Now) -> list[tuple[Key, str]]:
    """What someone of the role chose by a change of the data: what a merge was made into, the classes it made."""
    out = [((CLASS, text_of(i)), "made") for i in change["detail"].get("made") or ()]
    ask = change["detail"].get("ask") or {}
    type_, target, root = MERGED.get(change["kind"]), text_of(ask.get("target")), text_of(ask.get("root"))
    if type_ is not None and target:
        out.append(((type_, target if type_ != WORD else now.word_id(root, target) if root else f"|{target}"), "merge"))
    return out


def _verdict(decided: Mapping[Key, Verdict], item: Item) -> Optional[Verdict]:
    """(A 活動 put together in every 大分類 has one verdict for all of them.)"""
    found = [v for v in (decided.get(item.key), decided.get((WORD, f"|{item.name}")) if item.type == WORD else None) if v is not None]
    return max(found, key=lambda v: v.at, default=None)


class NewsDesk:
    """新しく増えた項目's part of the desk (DataManageDesk)."""

    if TYPE_CHECKING:
        client: EsriClient
        config: Any
        user: str
        now: Callable[[], int]
        kept: dict
        managed: Managed
        _here: Callable[[], Here]

    # ---- what is new ----

    def news(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """What is not looked at yet and what was, the newest first; before it is begun, how many there would be (`choices`)."""
        review = Review(self.managed, self.kept)
        now = Now(self._here())
        if review.start is None:
            items = now.dated(now.items().values(), every=True)
            since = {days: self.now() - days * DAY_MS for days in DAYS}
            return {"started": None, "choices": [{"days": d, "count": sum(1 for i in items if i.at >= t)} for d, t in since.items()], "news": [], "kept": [], "why": now.why}
        new, kept = self._sorted(review, now)
        who = self._who()
        dated = {i.key: i for i in now.dated([*new, *(i for i, _v in kept)])}

        def value(i: Item) -> dict[str, Any]:
            i = dated[i.key]
            return {"type": i.type, "id": i.id, "name": i.name, "kind": i.kind, "typed": i.typed, **who(i.by), "at": i.at or None}

        def newest(rows: list[dict[str, Any]], when: str) -> list[dict[str, Any]]:
            return sorted(rows, key=lambda r: (-(r[when] or 0), r["type"], r["kind"], r["name"]))

        start, detail = review.start, review.start["detail"]
        return {"started": {"by": who(start["by"])["by"], "at": start["at"], "since": detail.get("since"), "days": detail.get("days")}, "choices": [],
                "news": newest([value(i) for i in new], "at"),
                "kept": newest([{**value(i), "how": v.how, "decidedBy": who(v.by)["by"], "decidedAt": v.at or None} for i, v in kept], "decidedAt"), "why": now.why}

    def news_count(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """How many are not looked at yet (null: not begun), for the menu."""
        review = Review(self.managed, self.kept)
        return {"count": None if review.start is None else len(self._sorted(review, Now(self._here()))[0])}

    @staticmethod
    def _sorted(review: Review, now: Now) -> tuple[list[Item], list[tuple[Item, Verdict]]]:
        """The items there were not when it was begun: those not looked at yet, those that were."""
        known, decided = review.known(now), review.decided(now)
        new: list[Item] = []
        kept: list[tuple[Item, Verdict]] = []
        for item in now.items().values():
            if item.key in known:
                continue
            verdict = _verdict(decided, item)
            if verdict is not None and verdict.how:
                kept.append((item, verdict))
            else:
                new.append(item)
        return new, kept

    def _who(self) -> Callable[[str], dict[str, str]]:
        """A user name or a 記録者名 as the person is shown: {by, team}."""
        try:
            rows = load_users(self.client, self.config.users) if self.config.users is not None else []
        except EsriError:
            rows = []
        known = {**{r.recorder.casefold(): r for r in reversed(rows) if r.recorder}, **{r.user.casefold(): r for r in rows}}

        def said(name: str) -> dict[str, str]:
            r = known.get(name.strip().casefold())
            return {"by": (r.recorder or r.user) if r else name.strip(), "team": r.team if r else ""}

        return said

    # ---- one of them ----

    def news_item(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{type, id}: who uses an item (`people`: with how many records, the most first), and the last records that say a 活動 or an individual."""
        now, type_, id_ = Now(self._here()), text_of(ask.get("type")), text_of(ask.get("id"))
        root, word = now.root(id_) if type_ == WORD else (now.index.of_id(id_), "")
        if type_ not in TYPES or not id_ or (type_ == CLASS and not root):
            raise CheckError("その項目なし（ほかの人が変更した可能性。「更新」で取得し直す）")
        people: dict[str, int] = {}
        latest: list[dict[str, Any]] = []
        who = self._who()
        for records in self.managed.records:
            if type_ == MEMBER:
                more = records.where_of(memberId=[id_])
            else:
                more = records.where_of([root], now.index.below(root), **({"activity": [word]} if type_ == WORD else {}))
            for (kind, class_id, by), n, _last in records.added_up(("kind", "classId", "recordedBy"), more):
                if type_ == MEMBER or within(now.index.kind(kind, class_id), path_of(root)):
                    name = who(by)["by"]
                    people[name] = people.get(name, 0) + n
            if type_ != CLASS:
                latest += self._latest(records, more, now.index)
        latest.sort(key=lambda r: -(r["at"] or 0))
        return {"people": [{"name": name, "rows": n} for name, n in sorted(people.items(), key=lambda p: (-p[1], p[0]))], "latest": latest[:LATEST]}

    def _latest(self, records: Records, more: str, index: ClassIndex) -> list[dict[str, Any]]:
        rows = records.latest(more, ("kind", "classId", "activity", "imageTime", "namedAreaObjectId"), LATEST)
        places = self._places([int(r["namedAreaObjectId"]) for r in rows if r["namedAreaObjectId"]])
        return [{"kind": index.kind(text_of(r["kind"]), text_of(r["classId"])), "activity": text_of(r["activity"]), "at": r["imageTime"],
                 "place": places.get(r["namedAreaObjectId"], "")} for r in rows]

    def _places(self, oids: Sequence[int]) -> dict[int, str]:
        """The names of some 地名のポリゴン ({} when they cannot be read: the records are shown without)."""
        settings = settings_for(self.config)
        if not oids or settings is None:
            return {}
        source = settings.areas
        try:
            oid = self.client.layer(source.url).object_id_field
            found = self.client.query_all(source.url, f"{oid} IN ({','.join(str(i) for i in dict.fromkeys(oids))})", out_fields=f"{oid},{source.fields['name']}", geometry=False)
        except EsriError:
            return {}
        return {x["attributes"][oid]: text_of(x["attributes"].get(source.fields["name"])) for x in found}

    # ---- begun, left as it is, put back ----

    def news_start(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{days}: begun: what was added before is known. (Its row is written last: broken off before, it is not begun.)"""
        days = ask.get("days")
        if days not in DAYS:
            raise CheckError(f"いつから増えたものを見るかを選択（{'・'.join(str(d) for d in DAYS)} 日前）")
        if Review(self.managed, self.kept).start is None:
            now, at = Now(self._here()), self.now()
            since = at - days * DAY_MS
            items = now.dated(now.items().values(), every=True)
            if now.why:
                raise CheckError(now.why)
            changes, change_id, order = self.managed.changes, new_id("DC-"), 1
            for type_ in TYPES:
                order = changes.add_items(change_id, order, type_, {i.id: 1 for i in items if i.type == type_ and i.at < since})
            known = sum(1 for i in items if i.at < since)
            changes.add({"id": change_id, "kind": REVIEW_START, "state": CHANGE_DONE, "rows": known, "total": known, "by": self.user, "at": at, "beat": at, "doneAt": at,
                         "detail": {"days": days, "since": since}})
            audit.record("edit", "news-start", f"{days} 日前から", count=known, detail={"change": change_id})
        return self.news({})

    def _asked(self, ask: Mapping[str, Any]) -> list[Key]:
        given = ask.get("items")
        keys = [(text_of(i.get("type")), text_of(i.get("id"))) for i in given if isinstance(i, dict)] if isinstance(given, list) else []
        keys = list(dict.fromkeys(k for k in keys if k[0] in TYPES and k[1]))
        if not keys:
            raise CheckError("項目を選択")
        if len(keys) > MOST:
            raise CheckError(f"一度に選べるのは {MOST:,} 個まで")
        return keys

    def _looked_at(self, ask: Mapping[str, Any]) -> tuple[list[Item], dict[Key, Item], dict[Key, list[int]]]:
        """The items asked for that are still there (a 活動 always is), those of them that were looked at, and the rows that say so."""
        asked, review = self._asked(ask), Review(self.managed, self.kept)
        if review.start is None:
            raise CheckError("「新しく増えた項目」はまだ始めていない")
        now = Now(self._here())
        keys = [now.key(*key) for key in asked]
        there = {i.key: i for i in now.named()}
        there.update({key: Item(WORD, key[1], *reversed(now.root(key[1]))) for key in keys if key[0] == WORD})
        items, decided = [there[key] for key in dict.fromkeys(keys) if key in there], review.decided(now)
        rows: dict[Key, list[int]] = {}
        for r in review.rows:
            if r["state"] == CHANGE_DONE:
                rows.setdefault(review.key(r, now), []).append(r["oid"])
        return items, {i.key: i for i in items if (v := _verdict(decided, i)) is not None and v.how}, rows

    def news_keep(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{items: [{type, id}]}: left as they are, a row each."""
        items, done, _rows = self._looked_at(ask)
        at = self.now()
        self.managed.changes.add_all([self._row(i, {"state": CHANGE_DONE, "at": at, "beat": at, "doneAt": at}) for i in items if i.key not in done])
        return self._told("news-keep", items, at)

    def news_back(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{items}: not looked at after all. (One a merge chose has no row of its own: one is added that says so.)"""
        items, done, rows = self._looked_at(ask)
        at = self.now()
        back = {"state": CHANGE_UNDONE, "undoneBy": self.user, "undoneAt": at}
        self.managed.changes.update_all([oid for key in done for oid in rows.get(key, ())], back)
        self.managed.changes.add_all([self._row(i, {**back, "at": at, "beat": at}) for key, i in done.items() if key not in rows])
        return self._told("news-back", items, at)

    def _row(self, item: Item, values: Mapping[str, Any]) -> dict[str, Any]:
        return {"kind": REVIEW_KEEP, "before": item.called, "after": item.called, "by": self.user, "detail": {"type": item.type, "id": item.id}, **values}

    def _told(self, action: str, items: Sequence[Item], at: int) -> dict[str, Any]:
        if items:
            audit.record("edit", action, items[0].called, count=len(items), ids=[i.id for i in items])
        return {"items": [{"type": i.type, "id": i.id} for i in items], "by": self._who()(self.user)["by"], "at": at}


__all__ = ["NewsDesk"]
