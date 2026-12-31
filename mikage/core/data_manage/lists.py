"""
What 「データ管理」 lists to choose from, each with its records counted (the server adding them up): the classes, the known individuals, the 活動.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Sequence

from .. import errors
from ..dashboard_text import text_of
from ..esri import EsriClient, EsriError
from ..named_areas import settings_for
from ..obs.api import ALIAS_FIELD, ClassIndex, Individual, Taxon, activity_names, individuals_of, kind_of, large_class, same_writing, spellings_key, split_list
from ..tickets.api import load_people
from .plans import Here
from .records import Managed

#: (how many records, when the last was taken)
Count = tuple[int, int]
NONE: Count = (0, 0)
#: The polygons asked for at a time by their object ids.
AT_ONCE = 500


def _sum(counts: Iterable[Count]) -> Count:
    counts = list(counts)
    return sum(n for n, _t in counts), max((t for _n, t in counts), default=0)


def added(managed: Managed, read: Callable[[Any], Iterable[tuple[Any, Count]]]) -> tuple[dict[Any, Count], str]:
    """The records of every 保存先 added up by what `read` says of each; and why they could not be."""
    counts: dict[Any, Count] = {}
    try:
        for records in managed.records:
            for key, count in read(records):
                counts[key] = _sum((counts.get(key, NONE), count))
    except EsriError as error:
        return counts, f"記録の件数の取得に失敗: {errors.detailed(error)}"
    return counts, ""


def people(client: EsriClient, config: Any) -> list[dict[str, str]]:
    """Who the user names are, for those who made the changes."""
    names = load_people(client, config, "").names
    return sorted(({"user": u, "name": n} for u, n in names.items()), key=lambda p: p["name"].casefold())


def places(client: EsriClient, config: Any, oids: Iterable[int]) -> dict[int, str]:
    """The names of some 地名のポリゴン ({} when they cannot be read: the records are shown without)."""
    settings, ids = settings_for(config), sorted(set(oids))
    if not ids or settings is None:
        return {}
    source, out = settings.areas, {}
    try:
        oid = client.layer(source.url).object_id_field
        for n in range(0, len(ids), AT_ONCE):
            some = f"{oid} IN ({','.join(str(i) for i in ids[n:n + AT_ONCE])})"
            for x in client.query_all(source.url, some, out_fields=f"{oid},{source.fields['name']}", geometry=False):
                out[x["attributes"][oid]] = text_of(x["attributes"].get(source.fields["name"]))
    except EsriError:
        return {}
    return out


def classes(managed: Managed, taxa: Sequence[Taxon], index: ClassIndex) -> tuple[list[dict[str, Any]], str]:
    """The classes in their order (`rows`: its own records, `below`: with those below it), and why they were not counted ("" they were)."""
    counts, why = added(managed, lambda records: records.counts(index).items())
    below: dict[tuple[str, ...], Count] = {}
    for t in taxa:
        for d in range(1, len(t.path) + 1):
            path = tuple(t.path[:d])
            below[path] = _sum((below.get(path, NONE), counts.get(t.id or "", NONE)))
    out = []
    for t in taxa:
        n, last = below[tuple(t.path)]
        out.append({"id": t.id, "path": list(t.path), "aliases": split_list((t.specs or {}).get(ALIAS_FIELD, "")), "members": len(t.members or []),
                    "rows": counts.get(t.id or "", NONE)[0], "below": n, "last": last or None})
    return out, why


def written_alike(known: Iterable[Individual]) -> list[tuple[str, ...]]:
    """The individuals of a 大分類 whose names are written alike (or a name and another's 別名): their IDs."""
    alike: dict[tuple[str, str], dict[str, str]] = {}
    for x in known:
        for name in x.names:
            alike.setdefault((large_class(x.kind), spellings_key(name)), {}).setdefault(x.id, name)
    groups = [tuple(ids) for ids in alike.values() if len(ids) > 1 and all(same_writing(next(iter(ids.values())), n) for n in ids.values())]
    return list(dict.fromkeys(groups))


def individuals(here: Here) -> dict[str, Any]:
    """The known individuals in the classification's order, and those of a 大分類 written alike (their names, or a name and another's 別名)."""
    counts, why = added(here.managed, lambda records: ((i, (n, t)) for (i,), n, t in records.added_up(("memberId",)) if i))
    known = individuals_of(here.taxa, here.kept_members)
    out = []
    for x in known:
        n, last = counts.get(x.id, NONE)
        out.append({"id": x.id, "name": x.name, "aliases": list(x.aliases), "kind": x.kind, "classId": x.class_id, "rows": n, "last": last or None})
    return {"individuals": out, "alike": [list(ids) for ids in written_alike(known)], "why": why}


def activities(here: Here) -> dict[str, Any]:
    """
    The 活動 by 大分類: those its classes name (`classes`: which), then those only its records say; at last those of the settings file no
    class names and no record says (`root` ""). As they are written: one left in its former name is seen here.
    """
    index = ClassIndex(here.taxa, here.former)
    counts, why = added(here.managed, lambda records: (((large_class(index.kind(kind, class_id)), word), (n, t))
                                                        for (kind, class_id, word), n, t in records.added_up(("kind", "classId", "activity")) if word))
    named: dict[tuple[str, str], list[str]] = {}
    for t in here.taxa:
        for word in activity_names(t.activities):
            named.setdefault((t.path[0], word), []).append(kind_of(t.path))
    given = activity_names(here.vocabulary.activities)
    keys = list(dict.fromkeys([*named, *counts]))
    keys += [("", w) for w in given if not any(word == w for _root, word in keys)]
    order = {root: n for n, root in enumerate(dict.fromkeys([*(t.path[0] for t in here.taxa), *(root for root, _w in keys)]))}
    out = []
    for root, word in sorted(keys, key=lambda k: (not k[0], order.get(k[0], 0))):
        n, last = counts.get((root, word), NONE)
        out.append({"root": root, "word": word, "classes": named.get((root, word), []), "settings": word in given, "rows": n, "last": last or None})
    return {"activities": out, "why": why}


__all__ = ["activities", "added", "classes", "individuals", "people", "places", "written_alike"]
