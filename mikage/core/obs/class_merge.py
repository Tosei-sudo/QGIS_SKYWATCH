"""
分類の統合 (tsudo 2026-12-30 「一番欲しいのが、分類の統合ツール。削除して振り直すの大変すぎるから…」; the design
https://claude.ai/artifact/S9NjTL5i6uvkf4Q7X137kv): several classes made one. Nothing is asked of a server here: what a merge makes of a
classification (`plan_merge`), and of the records (`RecordShift`). core/data_manage does it, one step after another.

* The classes below a merged one go below the kept one: one of a name there already is made one with it, the others move.
* Their known individuals too, by name (width, case and spaces aside): of two of one name, the kept class's stays.
* What the classes say (活動・諸元・平面図・個体名の呼び方): said by one, it is kept; said by both in different words, one is chosen
  (`Choice`; 活動 and lists: both). Photos and 別名 are put together, and the merged classes' names may stay as 別名.

The classification is looked at as rows (`rows_of`): a class each, and an individual each, by their ids. A merge is what each row was and
is after (`MergePlan.items`), kept in TBL_DATA_CHANGE_ITEM, so that it is carried on with after a break, and taken back (`shifted`) without
touching what others changed since.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Iterable, Mapping, Optional, Sequence

from .activities import activity_rows, activity_text
from .candidates import apart, candidates_json, candidates_of, common_kind, kept_candidates
from .class_ids import ClassIndex, ClassMark, MarkQuery, plain_kind
from .former_names import NamePair, covering, renamed
from .parts import plan_at
from .taxonomy import (
    ALIAS_FIELD, SpecField, Taxon, activities_at, kind_of, name_label_of, path_of, same_name, specs_at, split_list, taxa_from_json,
)

#: The keys of a classification's rows: a class (its 分類 ID), an individual (its 個体 ID, else its class's and its name).
CLASS, MEMBER = "C:", "M:"
#: Choice.chosen: what both say, together.
BOTH = "both"
#: What is chosen between, as said on the page.
LABELS = {"activities": "活動", "nameLabel": "個体の名前の呼び方", "plan": "平面図"}

Row = dict[str, Any]
Items = dict[str, list]


@dataclass(frozen=True)
class Option:
    """One of the values to choose between: the classes that say it, and it in words."""
    id: str
    kinds: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Choice:
    """An item that the merged classes and the kept one say differently."""
    key: str
    #: The kept class, as a kind.
    kind: str
    label: str
    options: tuple[Option, ...]
    #: Whether both may be kept (活動, a list).
    both: bool
    #: The option's id, or BOTH.
    chosen: str


@dataclass
class MergePlan:
    """What a merge makes of a classification."""
    #: Each merged class and what it became, then the classes below whose name or id is not what follows from these.
    pairs: tuple[NamePair, ...] = ()
    #: Each row (rows_of) that changes: [before, after] (after None: gone).
    items: Items = field(default_factory=dict)
    #: The individuals made one with another: their ids.
    members: dict[str, str] = field(default_factory=dict)
    choices: list[Choice] = field(default_factory=list)
    #: The classes made one with another, by 分類 ID.
    gone: tuple[str, ...] = ()
    #: How many classes below, and individuals, are (made one with the kept class's, moved).
    below: tuple[int, int] = (0, 0)
    individuals: tuple[int, int] = (0, 0)


# ---- a classification as rows ----------------------------------------------------------------------------

def rows_of(taxa: Iterable[Taxon]) -> dict[str, Row]:
    """A classification (its classes with their ids) as rows: `at` its place, `of` an individual's class."""
    taxa = list(taxa)
    out: dict[str, Row] = {}
    for i, t in enumerate(taxa):
        own = t.to_json()
        out[f"{CLASS}{t.id}"] = {**{k: v for k, v in own.items() if k not in ("id", "members")}, "at": i}
    for t in taxa:
        for n, name in enumerate(t.members or []):
            m = t.member(name)
            said = m.to_json()
            out[f"{MEMBER}{m.id or f'{t.id}/{name}'}"] = {**(said if isinstance(said, dict) else {"name": said}), "of": t.id, "at": n}
    return out


def taxa_of(rows: Mapping[str, Row]) -> list[Taxon]:
    """The classification of its rows."""
    def placed(head: str) -> list[tuple[str, Row]]:
        found = [(k[len(head):], v) for k, v in rows.items() if k.startswith(head)]
        return sorted(found, key=lambda x: x[1].get("at", 0))

    members: dict[str, list[Row]] = {}
    for i, row in placed(MEMBER):
        own = {k: v for k, v in row.items() if k not in ("of", "at")}
        members.setdefault(row["of"], []).append(own if "/" in i else {**own, "id": i})
    return taxa_from_json([{**{k: v for k, v in row.items() if k != "at"}, "id": i, "members": members.get(i, [])} for i, row in placed(CLASS)])


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(b, ensure_ascii=False, sort_keys=True)


def _once(items: Iterable[Any], key: Callable[[Any], Any] = lambda x: x) -> list:
    """The items, the first of each key."""
    out: dict[Any, Any] = {}
    for x in items:
        out.setdefault(key(x), x)
    return list(out.values())


# ---- what a merge makes of it ------------------------------------------------------------------------------

class _Places:
    """Where the classes of merged branches go: under the kept class, those of a name there already to it."""

    def __init__(self, stay: Iterable[Taxon], pairs: Mapping[tuple[str, ...], tuple[str, ...]]):
        self.pairs = pairs
        self.names: dict[tuple[str, ...], dict[str, str]] = {}
        for t in stay:
            self.names.setdefault(tuple(t.path[:-1]), {}).setdefault(same_name(t.path[-1]), t.path[-1])

    def of(self, path: Sequence[str]) -> tuple[str, ...]:
        head = next(tuple(path[:d]) for d in range(len(path), 0, -1) if tuple(path[:d]) in self.pairs)
        out = self.pairs[head]
        for name in path[len(head):]:
            out = (*out, self.names.setdefault(out, {}).setdefault(same_name(name), name))
        return out


@dataclass
class _Group:
    """Classes made one: the first stays (its id too)."""
    path: tuple[str, ...]
    classes: list[Taxon]


def refusal(taxa: Sequence[Taxon], sources: Sequence[str], target: str) -> str:
    """Why classes (分類 IDs) cannot be made one with another; "" when they can."""
    by_id = {t.id: t for t in taxa}
    if target not in by_id or any(i not in by_id for i in sources):
        return "選んだ分類が分類体系にない（ほかの人が変更した可能性。「更新」で取得し直す）"
    if not sources or target in sources or len(set(sources)) != len(sources):
        return "統合する分類を 2 つ以上選択"
    kept = by_id[target].path
    above = next((by_id[i].path for i in sources if by_id[i].path == kept[:len(by_id[i].path)]), None)
    return f"「{kind_of(kept)}」は「{kind_of(above)}」の下の分類なので残せない。「{above[-1]}」を残す分類に選択" if above else ""


def plan_merge(taxa: Sequence[Taxon], sources: Sequence[str], target: str, chosen: Optional[Mapping[str, str]] = None, keep_names: bool = True,
               fields: Sequence[SpecField] = ()) -> MergePlan:
    """
    The classes `sources` made one with `target` (分類 IDs). `chosen`: the options chosen by the choices' keys; `keep_names`: the merged
    names stay as 別名 of the kept class; `fields`: the specification fields (which are lists). ValueError: `refusal`.
    """
    why = refusal(taxa, sources, target)
    if why:
        raise ValueError(why)
    by_id = {t.id: t for t in taxa}
    kept = by_id[target]
    groups, going = _grouped(taxa, {tuple(by_id[i].path): tuple(kept.path) for i in sources})
    making = _Making(taxa, chosen or {}, keep_names, {f.name for f in fields if f.type == "list"})
    for group in groups:
        making.group(group)
    pairs = [NamePair(kind_of(by_id[i].path), kind_of(kept.path), i, target) for i in sources]
    below = [(t, group) for t, group in going if t.id not in sources]
    for t, group in sorted(below, key=lambda x: len(x[0].path)):
        now, first = kind_of(group.path), group.classes[0]
        if renamed(kind_of(t.path), pairs) != now or t.id != first.id:
            pairs.append(NamePair(kind_of(t.path), now, t.id or "", first.id or ""))
    gone = tuple(t.id for g in groups for t in g.classes[1:])
    joined = len({t.id for t, _group in below} & set(gone))
    return MergePlan(tuple(pairs), making.items(), making.members, making.choices, gone, (joined, len(below) - joined), (making.joined, making.moved))


def _grouped(taxa: Sequence[Taxon], heads: Mapping[tuple[str, ...], tuple[str, ...]]) -> tuple[list[_Group], list[tuple[Taxon, _Group]]]:
    """
    The classes by the path each has after the branches of `heads` go under the class theirs becomes (those of one path are made one),
    and the classes of these branches with their groups. ValueError: a class would be called as a merged one.
    """
    def merged(path: Sequence[str]) -> bool:
        return any(tuple(path[:d]) in heads for d in range(1, len(path) + 1))

    stay = [t for t in taxa if not merged(t.path)]
    places = _Places(stay, heads)
    groups = {tuple(t.path): _Group(tuple(t.path), [t]) for t in stay}
    going = []
    for t in (t for t in taxa if merged(t.path)):
        path = places.of(t.path)
        group = groups.setdefault(path, _Group(path, []))
        group.classes.append(t)
        going.append((t, group))
    clash = next((g for g in groups.values() if tuple(g.classes[0].path) != g.path and merged(g.path)), None)
    if clash is not None:
        raise ValueError(f"「{kind_of(clash.classes[0].path)}」が「{kind_of(clash.path)}」になり、統合する分類と同じ名前になる。先に名前を変更")
    return list(groups.values()), going


class _Making:
    """The rows after a merge, a group of classes after another."""

    def __init__(self, taxa: Sequence[Taxon], chosen: Mapping[str, str], keep_names: bool, lists: Collection[str]):
        self.taxa, self.chosen, self.keep_names, self.lists = list(taxa), chosen, keep_names, lists
        self.before = rows_of(taxa)
        self.after = dict(self.before)
        self.of_class: dict[str, list[str]] = {}
        for key, row in self.before.items():
            if key.startswith(MEMBER):
                self.of_class.setdefault(row["of"], []).append(key)
        self.members: dict[str, str] = {}
        self.choices: list[Choice] = []
        self.joined = self.moved = 0

    def items(self) -> Items:
        return {k: [row, self.after.get(k)] for k, row in self.before.items() if k not in self.after or not _same(row, self.after[k])}

    def group(self, group: _Group) -> None:
        first, *others = group.classes
        key = f"{CLASS}{first.id}"
        if tuple(first.path) != group.path:
            # (After those of the kept class: normalize puts it below its parent, in the order they come.)
            self.after[key] = {**self.after[key], "path": list(group.path), "at": len(self.before) + self.before[key]["at"]}
        if not others:
            return
        self.after[key] = self._said(first, others, self.after[key])
        for t in others:
            del self.after[f"{CLASS}{t.id}"]
        self._individuals(first, others)

    # ---- what the class says ----

    def _said(self, first: Taxon, others: Sequence[Taxon], row: Row) -> Row:
        out = dict(row)
        kind = kind_of(row["path"])
        for name, now in (("activities", activities_at(self.taxa, first.path)[0]), ("nameLabel", name_label_of(self.taxa, first.path)),
                          ("plan", _plan(plan_at(self.taxa, first.path)[0]))):
            said = [(t, self.before[f"{CLASS}{t.id}"].get(name)) for t in others]
            value = self._one(f"{first.id}|{name}", kind, LABELS[name], first, now, said, name == "activities")
            if value is not None:
                out[name] = value
        specs = self._specs(first, others, kind, dict(out.get("specs") or {}))
        out = {**out, "specs": specs} if specs else out
        photos = _once([*(first.photos or []), *(p for t in others for p in t.photos or [])])
        fields = _once([*(out.get("fields") or []), *(f for t in others for f in self.before[f"{CLASS}{t.id}"].get("fields") or [])],
                       lambda f: f.get("name"))
        out = {**out, **({"photos": photos} if photos else {}), **({"fields": fields} if fields else {})}
        for name in ("levels", "parentNameLevels"):  # (The names of the depths from the root: those of a class as deep.)
            alike = next((self.before[f"{CLASS}{t.id}"].get(name) for t in others if len(t.path) == len(out["path"])), None)
            if alike and not out.get(name):
                out[name] = alike
        return out

    def _one(self, key: str, kind: str, label: str, first: Taxon, now: Any, said: Sequence[tuple[Taxon, Any]], both: bool) -> Any:
        """What the kept class says of an item (None: as it does now); a choice when it is not the same for all of them."""
        values: list[tuple[Any, list[Taxon]]] = [(now, [first])] if now else []
        for t, value in said:
            known = next((v for v in values if _same(v[0], value)), None)
            if known is not None:
                known[1].append(t)
            elif value:
                values.append((value, [t]))
        if not values or (now and len(values) == 1):
            return None
        if len(values) == 1:
            return values[0][0]
        options = tuple(Option(who[0].id or "", tuple(kind_of(t.path) for t in who), _words(value)) for value, who in values)
        wanted = self.chosen.get(key, "")
        picked = wanted if wanted in {o.id for o in options} or (both and wanted == BOTH) else BOTH if both else options[0].id
        self.choices.append(Choice(key, kind, label, options, both, picked))
        if picked == BOTH:
            return _together([v for v, _who in values])
        value = next(v for (v, _who), o in zip(values, options) if o.id == picked)
        return None if now and picked == first.id else value

    def _specs(self, first: Taxon, others: Sequence[Taxon], kind: str, specs: dict[str, str]) -> dict[str, str]:
        above = specs_at(self.taxa, first.path)
        for name in _once(n for t in others for n in t.specs or {}):
            if name == ALIAS_FIELD:
                continue
            said = [(t, (t.specs or {}).get(name)) for t in others]
            now = above[name][0] if name in above else None
            if name in self.lists:
                said, now = [(t, split_list(v or "")) for t, v in said], split_list(now or "")
            value = self._one(f"{first.id}|spec:{name}", kind, name, first, now, said, name in self.lists)
            if value is not None:
                specs[name] = "、".join(value) if isinstance(value, list) else value
        names = [*split_list(specs.get(ALIAS_FIELD, "")), *(a for t in others for a in split_list((t.specs or {}).get(ALIAS_FIELD, "")))]
        names += [t.path[-1] for t in others] if self.keep_names else []
        aliases = [a for a in _once(names, same_name) if same_name(a) != same_name(first.path[-1])]
        return {**specs, ALIAS_FIELD: "、".join(aliases)} if aliases else specs

    # ---- its individuals ----

    def _individuals(self, first: Taxon, others: Sequence[Taxon]) -> None:
        known = {same_name(self.after[k]["name"]): k for k in self.of_class.get(first.id, [])}
        at = len(known)
        for key in (k for t in others for k in self.of_class.get(t.id, [])):
            row = self.before[key]
            same = known.get(same_name(row["name"]))
            if same is None:
                self.moved += 1
                at += 1
                known[same_name(row["name"])] = key
                self.after[key] = {**row, "of": first.id, "at": at}
                continue
            self.joined += 1
            self.after[same] = _individual(self.after[same], row)
            del self.after[key]
            if "/" not in key and "/" not in same:
                self.members[key[len(MEMBER):]] = same[len(MEMBER):]


def _individual(row: Row, other: Row) -> Row:
    """Two rows of one individual made one: what the first does not say is as the other says."""
    out = {**other, **row}
    specs = {**(other.get("specs") or {}), **(row.get("specs") or {})}
    aliases = _once([a for r in (row, other) for a in split_list((r.get("specs") or {}).get(ALIAS_FIELD, ""))], same_name)
    if specs:
        out["specs"] = {**specs, **({ALIAS_FIELD: "、".join(aliases)} if aliases else {})}
    photos = _once([*(row.get("photos") or []), *(other.get("photos") or [])])
    fields = _once([*(row.get("fields") or []), *(other.get("fields") or [])], lambda f: f.get("name"))
    notes = _once(n for n in (row.get("note"), other.get("note")) if n)
    return {**out, **({"photos": photos} if photos else {}), **({"fields": fields} if fields else {}), **({"note": "\n".join(notes)} if notes else {})}


def _plan(plan: Any) -> Any:
    return plan.to_json() if plan is not None else None


def _words(value: Any) -> str:
    """A value to choose, in words."""
    if isinstance(value, list):
        return "、".join(value) if all(isinstance(v, str) and ":" not in v for v in value) else activity_text(value).replace("\n", "／")
    return f"部品 {len(value.get('parts') or [])} 個" if isinstance(value, dict) else str(value)


def _together(values: Sequence[Any]) -> list[str]:
    """Lists put together: 活動 by their headings, each word once."""
    rows: dict[str, list[str]] = {"": []}
    said: set[str] = set()
    for row in (r for v in values for r in activity_rows(v)):
        new = [w for w in row.words if w not in said]
        said.update(new)
        rows.setdefault(row.heading, []).extend(new)
    return [text for heading, words in rows.items() if words for text in ([f"{heading}: {words[0]}", *words[1:]] if heading else words)]


# ---- done, carried on with, taken back -----------------------------------------------------------------------

def _three_way(now: Row, was: Row, to: Row) -> tuple[Row, list[str]]:
    """A row changed from `was` to `to`, what is not as it `was` any more left; and what was left."""
    out, left = dict(now), []
    for k in dict.fromkeys([*was, *to]):
        if k == "at" or _same(was.get(k), to.get(k)):
            continue
        if k == "specs":
            specs, others = _three_way(now.get(k) or {}, was.get(k) or {}, to.get(k) or {})
            left += others
            out = {**out, k: specs} if specs else {x: v for x, v in out.items() if x != k}
        elif _same(now.get(k), was.get(k)):
            out = {**out, k: to[k]} if k in to else {x: v for x, v in out.items() if x != k}
            if k in ("path", "of"):
                out["at"] = to.get("at", 0) - 0.5  # (Before the one that has its place now.)
        elif not _same(now.get(k), to.get(k)):
            left.append(k)
    return out, left


@dataclass
class Shifted:
    """A classification's rows after a change was made (or taken back)."""
    rows: dict[str, Row]
    #: The rows' keys something of which was changed since, and so left: with what.
    left: dict[str, list[str]] = field(default_factory=dict)


def shifted(rows: Mapping[str, Row], items: Mapping[str, Sequence], back: bool = False, keep_gone: bool = False,
            former: Any = None) -> Shifted:
    """
    The rows after `items` (`back`: as they were before them): what others changed since is left as it is. `keep_gone`: the merged classes
    stay, without their individuals (they are taken off last: `without`). `former`: FormerNames, for a class whose parent has another
    name now. The classes nobody listed follow the ones above them. ValueError: a name is another class's now.
    """
    out, done = dict(rows), Shifted({})
    moves: list[NamePair] = []
    known = {kind_of(r["path"]) for k, r in rows.items() if k.startswith(CLASS)}

    def placed(row: Row) -> Row:
        up = kind_of(row.get("path", ())[:-1])
        now = former.kind_now(up, known) if former and up and up not in known else up
        return {**row, "path": [*path_of(now), row["path"][-1]]} if now != up else row

    for key, (before, after) in items.items():
        was, to = (after, before) if back else (before, after)
        now = rows.get(key)
        if to is None:
            if now is not None and not (keep_gone and key.startswith(CLASS)):
                del out[key]
        elif was is None:
            # (There already when the merge was left half way: put in its place all the same.)
            out[key] = {**(now or (placed(to) if "path" in to else to)), "at": to.get("at", 0) - 0.5}
        elif now is None:
            done.left[key] = ["削除"]
        else:
            out[key], left = _three_way(now, was, placed(to) if "path" in to and back else to)
            if left:
                done.left[key] = left
            if "path" in now and out[key]["path"] != now["path"]:
                moves.append(NamePair(kind_of(now["path"]), kind_of(out[key]["path"])))
    taken: dict[str, str] = {}
    for key, row in list(out.items()):
        if not key.startswith(CLASS):
            if f"{CLASS}{row['of']}" not in out:
                del out[key]
            continue
        if key in rows and key not in items:
            kind = kind_of(row["path"])
            out[key] = {**row, "path": path_of(renamed(kind, moves))}
        kind = kind_of(out[key]["path"])
        if kind in taken:
            raise ValueError(f"「{kind}」は、今ある分類と同じ名前")
        taken[kind] = key
    done.rows = out
    return done


def without(rows: Mapping[str, Row], gone: Collection[str]) -> tuple[dict[str, Row], list[str]]:
    """The rows without the classes `gone` (分類 IDs); and those that stay, as somebody has put another class (or an individual) under them."""
    out, stay = dict(rows), []
    kept = [r["path"] for k, r in rows.items() if k.startswith(CLASS) and k[len(CLASS):] not in gone]
    held = {r["of"] for k, r in rows.items() if k.startswith(MEMBER)}
    there = [(i, rows[f"{CLASS}{i}"]["path"]) for i in gone if f"{CLASS}{i}" in rows]
    for i, path in sorted(there, key=lambda x: -len(x[1])):
        if i in held or any(p[:len(path)] == path for p in kept):
            stay.append(kind_of(path))
            kept.append(path)
        else:
            del out[f"{CLASS}{i}"]
    return out, stay


# ---- the records -----------------------------------------------------------------------------------------------

class RecordShift:
    """What a merge makes of the records' 種別, ids, 候補の種別 and 対象物の名前 (each as ClassMark says it)."""

    def __init__(self, now: ClassIndex, after: ClassIndex, pairs: Sequence[NamePair], members: Mapping[str, str]):
        #: `now`: the classes as they are read while it is done; `after`: when it is done.
        self.now, self.after, self.pairs, self.members = now, after, tuple(pairs), members
        self.ids = {p.before_id: p.after_id for p in pairs if p.before_id and p.before_id != p.after_id}
        #: The names that said no more than a merged class, by its 大分類.
        self.words = {(path_of(p.before)[0], path_of(p.before)[-1]) for p in pairs}

    def kind(self, kind: str, class_id: str = "") -> str:
        """A kind after it."""
        return renamed(plain_kind(self.now.kind(kind, class_id)), self.pairs)

    def about(self, kind: str) -> bool:
        """Whether a kind is a class it changes, or below one."""
        return self._about(kind, "")

    def named(self, class_id: str) -> str:
        """What a class is called after it ("" none)."""
        return self.after.by_id.get(class_id, "")

    def query(self) -> MarkQuery:
        """The records it may change: of the merged classes and those below by every name and id they have had, their individuals'."""
        became = {p.before_id for p in self.pairs if p.before_id}
        ids = [i for i, k in self.now.by_id.items() if i in became or covering(k, self.pairs)]
        former = [p.before for pairs in self.now.former.changes for p in pairs if self.about(p.before)]
        roots = {path_of(p.before)[0] for p in self.pairs}
        return MarkQuery(kinds=tuple(dict.fromkeys([*(p.before for p in self.pairs), *former])),
                         class_ids=tuple(dict.fromkeys([*ids, *self.now.former.became(ids, self.now.by_id)])), members=tuple(self.members),
                         candidates_of=tuple(sorted(roots)), names=tuple(sorted({name for _root, name in self.words})))

    def _about(self, kind: str, class_id: str) -> bool:
        return class_id in self.ids or bool(kind) and any(covering(k, self.pairs) for k in (plain_kind(kind), plain_kind(self.now.kind(kind, class_id))))

    def of(self, mark: ClassMark) -> dict[str, str]:
        """What changes of a record ({} nothing): the attributes with what they become."""
        candidates = candidates_of(mark.candidates)
        others = any(self._about(c.kind, c.class_id) or c.member_id in self.members for c in candidates)
        was = plain_kind(self.now.kind(mark.kind, mark.class_id))
        # Called after a merged class, of another one of its 大分類 (its class was chosen again): the name is no class's any more.
        called = bool(was) and (path_of(was)[0], mark.object_name) in self.words
        if not (others or called or self._about(mark.kind, mark.class_id) or self._about(mark.read_kind, "") or mark.member_id in self.members):
            return {}
        out = {"kind": self.kind(mark.kind, mark.class_id), "read_kind": self.kind(mark.read_kind) if mark.read_kind else "",
               "member_id": self.members.get(mark.member_id, mark.member_id), "object_name": mark.object_name, "candidates": mark.candidates}
        if others:
            out |= self._settled(candidates, was, out["kind"], mark)
        if mark.read_kind and plain_kind(self.now.kind(mark.read_kind, "")) == was:
            out["read_kind"] = out["kind"]
        out["class_id"] = self.after.class_id(out["kind"])
        name, old, new = mark.object_name, path_of(was), path_of(out["kind"])
        if out["object_name"] == name and name and new and name not in new and (called or name in old or name in path_of(mark.kind)):
            # It was called after its class (same_thing.after_class): after the one it is of now.
            out["object_name"] = new[-1]
        said = {"kind": mark.kind, "class_id": mark.class_id, "member_id": mark.member_id, "read_kind": mark.read_kind,
                "object_name": mark.object_name, "candidates": mark.candidates}
        return {k: v for k, v in out.items() if v != said[k]}

    def _settled(self, candidates: Sequence[Any], was: str, kind: str, mark: ClassMark) -> dict[str, str]:
        """候補の種別 after it, and the kind when it was only their common class: of the one left, when they are one now."""
        moved = [replace(c, kind=self.kind(c.kind, c.class_id), member_id=self.members.get(c.member_id, c.member_id)) for c in candidates]
        moved = [replace(c, class_id=self.after.class_id(c.kind) if c.class_id else "") for c in moved]
        kept = kept_candidates(moved)
        open_ = was == common_kind([replace(c, kind=self.now.kind(c.kind, c.class_id)) for c in candidates])
        if kept:
            return {"candidates": candidates_json(kept), "kind": common_kind(kept) if open_ else kind}
        one = apart(moved)
        if not open_ or len(one) != 1:
            return {"candidates": "", "kind": kind}
        out = {"candidates": "", "kind": plain_kind(one[0].kind)}
        nameless = mark.object_name in ("", "対象物", *path_of(was))
        if one[0].member and not mark.member_id:
            out |= {"member_id": one[0].member_id, **({"object_name": one[0].member} if nameless else {})}
        elif mark.object_name and nameless:
            out["object_name"] = path_of(out["kind"])[-1]
        return out


class RecordReturn:
    """What taking a merge back makes of a record: as it was, unless it was changed since. `back`: the classes, taken back."""

    def __init__(self, back: ClassIndex):
        self.back = back

    def of(self, mark: ClassMark, before: Mapping[str, str], after: Mapping[str, str]) -> Optional[dict[str, str]]:
        """What changes of a record ({}: it is as it was already); None: it was changed since (left as it is)."""
        said = {"kind": mark.kind, "class_id": mark.class_id, "member_id": mark.member_id, "read_kind": mark.read_kind,
                "object_name": mark.object_name, "candidates": mark.candidates}
        out = dict(before)
        if "kind" in before:
            out["kind"] = self.back.kind(before["kind"], before.get("class_id", mark.class_id))
        if before.get("read_kind"):
            out["read_kind"] = self.back.kind(before["read_kind"], "")
        out = {k: v for k, v in out.items() if v != said[k]}
        return out if not out or all(self._same(k, said, after) for k in after if k != "class_id") else None

    def _same(self, k: str, said: Mapping[str, str], after: Mapping[str, str]) -> bool:
        """Whether an attribute is as the merge left it, its class renamed since or not."""
        if said[k] == after[k]:
            return True
        if k == "kind":
            return plain_kind(self.back.kind(said[k], said["class_id"])) == plain_kind(self.back.kind(after[k], after.get("class_id", said["class_id"])))
        if k == "read_kind":
            return plain_kind(self.back.kind(said[k], "")) == plain_kind(self.back.kind(after[k], ""))
        return k == "candidates" and self._classes(said[k]) == self._classes(after[k])

    def _classes(self, text: str) -> list[tuple[str, str]]:
        return [(plain_kind(self.back.kind(c.kind, c.class_id)), same_name(c.member)) for c in candidates_of(text)]


__all__ = ["BOTH", "Choice", "MergePlan", "Option", "RecordReturn", "RecordShift", "plan_merge", "refusal", "rows_of", "shifted", "taxa_of", "without"]
