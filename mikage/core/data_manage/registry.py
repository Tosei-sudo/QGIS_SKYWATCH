"""
データの点検's list of tables (docs/features/data-management.md 「データの点検」): which tables of the settings file have a 識別符号 of their own,
which of their attributes point at a row of another by its ID, and which say a class by its name. The checks (checks.py) are made from it: a
new table is a line here.

Left out are the tables that say what was so at the time (出力履歴, 撮像, 通報記録, the logs of approvals and quotas, 監査ログ), and チケット and
ダッシュボード, whose links are to things of other systems too.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional

from ..buildings import new_building_id
from ..config_links import links_of
from ..dashboard_text import new_id
from ..image_reviews import new_id as new_review_id
from ..knowledge.api import HEADS as KNOWLEDGE_IDS
from ..name_links import Link
from ..named_areas import settings_for
from ..obs.api import default_class_id, now_ms, path_of
from ..organizations import CLASS, ITEM_LABELS, NAMED_AREA, new_link_id, new_org_id
from ..organizations import BUILDING, EVENT, MEMBER, OBSERVATION, REFERENCE, THING
from ..plan.api import new_sight_id
from ..reference_info import new_id as new_info_id
from ..request.api import FOLLOWED
from ..sources import EsriSource
from .records import Managed, table_of

Said = Mapping[str, Any]
#: What can be done with a line of a check.
ALIGN, POINT, CLEAR, REMOVE, NUMBER = "align", "point", "clear", "remove", "number"
#: The classification and its individuals, the records and their things: what is pointed at beside the tables.
CLASSES, MEMBERS, RECORDS, THINGS = "classes", "members", "records", "things"
#: How a class is said by its name: one, several in a text (「; 」 between, or JSON), 大分類 alone.
PATH, PATHS, ROOTS = "path", "paths", "roots"


@dataclass(frozen=True)
class Place:
    """A table that is looked over."""
    key: str
    #: As the page and the changes say it.
    label: str
    source: EsriSource
    #: What says which row it is, for the person (the first that is not empty).
    names: tuple[str, ...]
    #: The role of its 識別符号 (its attribute's name when the settings have no role for it); "" none.
    id: str = ""
    #: How an empty one is given: "SAT-" numbers (the server's rule, else the next one), a function that makes one of what the row says, None by people alone.
    given: Any = None
    digits: int = 6
    #: A thing may be several rows (衛星 with a row a mode): those of the same of these (the first that is not empty) have one ID.
    same: tuple[str, ...] = ()
    #: What it is called in the plural sense of 「同じ名前の…」 ("" : its names are not compared), and what stands beside the name then.
    called: str = ""
    beside: tuple[str, ...] = ()
    #: A row that is called after another table's (a link after what it is of): the role of its ID, and the directory.
    of: Optional[tuple[str, str]] = None
    #: The roles read (put together by `Registry`).
    reads: frozenset = frozenset()


@dataclass(frozen=True)
class Pointer:
    """An attribute that holds the ID of a row of another table."""
    place: str
    role: str
    to: str
    #: What it points at, as said on the page (「上位の組織」).
    label: str
    fixes: tuple[str, ...] = (POINT, CLEAR)
    #: Only the rows that say this (role, one of these).
    when: Optional[tuple[str, tuple[str, ...]]] = None
    #: The role of the text beside it that has the thing's name.
    name: str = ""

    @property
    def key(self) -> str:
        return f"gone:{self.place}:{self.role}" + (f":{self.when[1][0]}" if self.when and len(self.when[1]) == 1 else "")


@dataclass(frozen=True)
class Kinds:
    """An attribute that says a class (or several) by its name alone."""
    place: str
    role: str
    form: str = PATH
    fixes: tuple[str, ...] = (POINT,)


@dataclass
class Registry:
    """The tables of a settings file that are looked over."""
    places: dict[str, Place] = field(default_factory=dict)
    pointers: list[Pointer] = field(default_factory=list)
    kinds: list[Kinds] = field(default_factory=list)
    #: The names kept beside an ID (core/config_links.py), each with the place it is in.
    links: list[tuple[str, Link]] = field(default_factory=list)
    #: What is pointed at by an ID: the places whose rows are that (several 衛星カタログ).
    directories: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: The 保存先 of the classification, by the key of their place; the layers of the others (their records are pointed at too).
    records: dict[str, Any] = field(default_factory=dict)
    others: list[EsriSource] = field(default_factory=list)

    # ---- put together ------------------------------------------------------------------------------

    def add(self, key: str, label: str, source: Optional[EsriSource], names: tuple[str, ...], id: str = "", given: Any = None, **more: Any) -> bool:
        """A table (one the settings do not have is left out; one of the same layer as another is that one)."""
        if source is None or not source.url or key in self.places:
            return False
        fields = dict(source.fields)
        if id and id not in fields:
            fields[id] = id  # (An attribute MIKAGE has no use for but the ID itself.)
        self.places[key] = Place(key, label, replace(source, fields=fields), names, id, given, **more)
        self.reads(key, [*names, id, *more.get("same", ()), *more.get("beside", ()), (more.get("of") or ("",))[0]])
        return True

    def reads(self, key: str, roles: Iterable[str]) -> None:
        place = self.places[key]
        self.places[key] = replace(place, reads=place.reads | {r for r in roles if r})

    def at(self, url: str) -> Optional[str]:
        """The place of a layer."""
        return next((k for k, p in self.places.items() if p.source.url.rstrip("/").lower() == url.rstrip("/").lower()), None)

    def point(self, place: str, role: str, to: str, label: str, fixes: tuple[str, ...] = (POINT, CLEAR), when: Any = None, name: str = "") -> None:
        there = to in self.directories or to in (CLASSES, RECORDS, THINGS) or to == MEMBERS and "individuals" in self.places
        if place in self.places and there and role in self.places[place].source.fields:
            self.pointers.append(Pointer(place, role, to, label, fixes, when, name))
            self.reads(place, [role, name, when[0] if when else ""])

    def said(self, place: str, role: str, form: str = PATH, fixes: tuple[str, ...] = (POINT,)) -> None:
        if place in self.places:
            self.kinds.append(Kinds(place, role, form, fixes))
            self.reads(place, [role])

    def link(self, link: Link) -> None:
        """A name kept beside an ID: the table it is in by its attributes' names."""
        key = self.at(link.url)
        columns = {c: c for c in (link.id, *link.names)}
        if key is None:
            key = table_of(link.url).replace("records:", "links:", 1)
            self.add(key, link.label or "紐付け", EsriSource(link.url, columns), link.names)
        place = self.places[key]
        self.places[key] = replace(place, source=replace(place.source, fields={**place.source.fields, **columns}))
        self.reads(key, columns)
        self.links.append((key, link))


def _lower(_said: Said) -> str:
    return str(uuid.uuid4())


def _upper(_said: Said) -> str:
    return str(uuid.uuid4()).upper()


def _made(make: Callable[..., str], *given: Any) -> Callable[[Said], str]:
    return lambda _said: make(*given)


def _class_id(said: Said) -> str:
    """(The one MIKAGE reads it with meanwhile.)"""
    return default_class_id(path_of(str(said.get("path") or "")))


def registry_of(config: Any, managed: Managed) -> Registry:
    """The tables of the settings file, what they point at, and which names stand beside IDs."""
    r = Registry()

    def of(*names: str) -> Any:
        value = config
        for name in names:
            value = value.get(name) if isinstance(value, dict) else getattr(value, name, None)
        return value

    _records(r, managed)
    r.others = [EsriSource(s.url, dict(s.fields)) for s in getattr(config, "observation_stores", None) or [] if r.at(s.url) is None]
    _areas(r, settings_for(config))
    _organizations(r, of("organizations"))
    _buildings(r, of("buildings"), of("sight"))
    _events(r, of("events"), of("reference_info"))
    _knowledge(r, of("knowledge", "tables") or {}, of("training", "exercises"), of("glossary"))
    _satellites(r, config)
    _requests(r, config)
    r.add("rules", "通報の条件", of("alert_reports", "rules"), ("kind", "area"), "ALERT_RULE_ID", "ALERT-")
    r.add("geofences", "通報のジオフェンス", of("alert_reports", "geofences"), ("name",), "id", "GF-", called="ジオフェンス")
    r.add("imageReviews", "画像の評価", of("image_reviews"), ("imageName", "imageId"), "id", lambda _said: new_review_id(now_ms()))
    r.directories = {**{k: (k,) for k in _DIRECTORIES if k in r.places}, **r.directories}
    _pointers(r)
    for link in links_of(config):
        if not link.written and not link.inside:
            r.link(link)
    return r


#: The places other tables point at by an ID, under their own key.
_DIRECTORIES = ("areas", "areaCategories", "areaLists", "organizations", "buildings", "openings", "events", "references", "knowledge", "exercises",
                "stations", "modes")


def _records(r: Registry, managed: Managed) -> None:
    several = len(managed.records) > 1
    for records in managed.records:
        c = records.config
        source = EsriSource(c.url, dict(c.fields), c.where)
        r.add(records.table, f"観測記録（{c.label}）" if several else "観測記録", source, ("objectName", "kind", "imageName"), "id", _lower)
        r.reads(records.table, ["kind", "classId", "memberId", "readKind", "candidates", "objectId", "deleted", "imageTime", "activity"])
        r.records[records.table] = records
        if c.parts is not None:
            r.add(f"parts:{records.table}"[:64], "可動部の記録", EsriSource(c.parts.url, dict(c.parts.fields)), ("name", "recordId"))
    table = managed.taxonomy.config
    r.add("taxonomy", "分類の表", EsriSource(table.url, dict(table.fields)), ("path",), "id", _class_id)
    if table.members is not None:
        r.add("individuals", "個体の表", EsriSource(table.members.url, dict(table.members.fields)), ("name",), "id", _lower,
              called="個体")


def _areas(r: Registry, areas: Any) -> None:
    if areas is None:
        return
    r.add("areas", "地名（共有の関心地域）", areas.areas, ("name",), "id", areas.id_prefix, digits=areas.id_digits, called="地域", beside=("country", "kind"))
    r.add("areaCategories", "地域のカテゴリー", areas.categories, ("name",), "id", called="カテゴリー", beside=("parent",))
    if areas.lists is not None:
        r.add("areaLists", "管理番号リスト", areas.lists.lists, ("name",), "id", _lower)
        r.add("areaListItems", "管理番号リストの項目", areas.lists.items, ("list",), of=("list", "areaLists"))


def _organizations(r: Registry, organizations: Any) -> None:
    if organizations is not None:
        r.add("organizations", "組織", organizations.table, ("name",), "id", _made(new_org_id), called="組織", beside=("country", "kind"))
        r.add("organizationLinks", "組織の紐付け", organizations.links, ("org",), "id", _made(new_link_id), of=("org", "organizations"))


def _buildings(r: Registry, buildings: Any, sight: Any) -> None:
    def of(name: str, other: str) -> Any:
        return getattr(buildings, name, None) or getattr(sight, other, None)

    r.add("buildings", "建物台帳", of("ledger", "footprints"), ("name",), "id", _made(new_building_id))
    three_d = of("three_d", "buildings3d")
    if three_d is not None:
        fields = {("building" if k == "id" else k): v for k, v in three_d.fields.items()}  # (Its `id` is the building's.)
        r.add("buildings3d", "建物の 3D", replace(three_d, fields=fields), ("name", "building"), "BUILDING_3D_ID", "B3D-")
    r.add("openings", "建物の開口部", of("openings", "openings"), ("name",), "id", _made(new_sight_id))
    r.add("buildingAreas", "建物と地域の紐付け", of("area_links", "area_links"), ("building",), of=("building", "buildings"))
    r.add("sightTargets", "見通しの対象", getattr(sight, "targets", None), ("name",), "id", _made(new_sight_id))


def _events(r: Registry, events: Any, references: Any) -> None:
    if events is not None:
        r.add("events", "イベント", events.layer, ("name",), "id", _lower)
        r.add("eventLinks", "イベントの紐付け", events.links, ("event",), of=("event", "events"))
    if references is not None:
        r.add("references", "参考情報", references.layer, ("title",), "id", _made(new_info_id))
        r.add("referenceLinks", "参考情報の紐付け", references.links, ("info",), of=("info", "references"))


def _knowledge(r: Registry, tables: Any, exercises: Any, glossary: Any) -> None:
    r.add("knowledge", "ナレッジの記事", tables.get("url"), ("title",), "id", _made(new_id, KNOWLEDGE_IDS["url"]))
    r.add("knowledgeLinks", "ナレッジの記事と分類", tables.get("links"), ("article",), "id", _made(new_id, KNOWLEDGE_IDS["links"]), of=("article", "knowledge"))
    r.add("knowledgeFigures", "ナレッジの写真", tables.get("figures"), ("file", "id"), "id", _made(new_id, KNOWLEDGE_IDS["figures"]))
    r.add("knowledgeRevisions", "ナレッジの版", tables.get("revisions"), ("title",), "id", _made(new_id, KNOWLEDGE_IDS["revisions"]))
    if exercises is not None:
        r.add("exercises", "練習の問題", EsriSource(exercises.exercises, {"id": "EXERCISE_ID", "title": "TITLE", "kinds": "TARGET_KINDS"}), ("title",), "id",
              _lower)
        r.add("answers", "練習の正解", EsriSource(exercises.answers, {"id": "ANSWER_ID", "exercise": "EXERCISE_ID", "kind": "KIND"}), ("kind",), "id", "ANS-")
    r.add("glossary", "備考の単語集", glossary, ("term",), "TERM_ID", "TERM-")


def _satellites(r: Registry, config: Any) -> None:
    satellites, modes = [], []
    for n, c in enumerate(getattr(config, "satellite_catalogs", None) or []):
        if c.url and c.fields.get("name"):
            source = EsriSource(c.url, {"satId": "SAT_ID", **{k: v for k, v in c.fields.items() if isinstance(v, str)}}, None)
            if r.add(f"satellites{n or ''}", f"衛星（{c.label}）" if n else "衛星", source, ("name",), "satId", "SAT-", same=tuple(k for k in ("id", "name") if k in source.fields)):
                satellites.append(f"satellites{n or ''}")
    for n, c in enumerate(getattr(config, "sensor_catalogs", None) or []):
        if c.url and c.fields.get("mode"):
            source = EsriSource(c.url, {"modeId": "MODE_ID", **{k: v for k, v in c.fields.items() if isinstance(v, str)}}, None)
            if r.add(f"modes{n or ''}", f"センサーモード（{c.label}）" if n else "センサーモード", source, ("mode", "sensor"), "modeId", "MODE-"):
                modes.append(f"modes{n or ''}")
    r.directories.update({k: tuple(v) for k, v in (("satellites", satellites), ("modes", modes)) if v})
    r.add("satelliteModes", "衛星とモードの紐付け", getattr(config, "satellite_modes", None), ("satellite",), "id", _upper, of=("satellite", "satellites"))
    stations = getattr(config, "ground_stations", None)
    if stations is not None:
        r.add("stations", "地上局", stations.table, ("name",), "id", "GS-", called="地上局")
        r.add("stationLinks", "衛星と地上局", stations.links, ("system", "satellite"), "id", _upper, of=("station", "stations"))
        r.add("steps", "処理の工程", stations.steps, ("name",), "id", "STEP-")
    r.add("outages", "衛星の障害情報", getattr(config, "satellite_outages", None), ("satellite", "system"), "id")


def _requests(r: Registry, config: Any) -> None:
    requests = []
    for n, s in enumerate(getattr(config, "request_stores", None) or []):
        more = f"（{s.label}）" if n else ""
        if r.add(f"requests{n or ''}", f"撮像依頼{more}", EsriSource(s.url, dict(s.fields), getattr(s, "where", None)), ("name", "id"), "id", _upper):
            requests.append(f"requests{n or ''}")
        if s.groups:
            r.add(f"teams{n or ''}", f"チーム{more}", EsriSource(s.groups, dict(s.group_fields)), ("name",), "id", "TEAM-", called="チーム", beside=("parent",))
        if s.quotas:
            r.add(f"quotas{n or ''}", f"年間撮像上限{more}", EsriSource(s.quotas, dict(s.quota_fields)), ("sensor", "mode"), "id", "QUOTA-")
    if requests:
        r.directories["requests"] = tuple(requests)
    r.add("joinRules", "画像の結合ルール", getattr(config, "image_join_rules", None), ("name",), "id", "JR-", called="結合ルール")


#: What the links of 組織, イベント and 参考情報 are to (ITEM_TYPE), and where it is looked for. A 画像 is left: a catalog may not have it any more.
_ITEMS = {MEMBER: MEMBERS, CLASS: CLASSES, THING: THINGS, OBSERVATION: RECORDS, NAMED_AREA: "areas", BUILDING: "buildings", EVENT: "events", REFERENCE: "references"}


def _pointers(r: Registry) -> None:
    """What points at what by an ID, and the classes said by their names."""
    link = (REMOVE,)
    r.point("organizations", "parent", "organizations", "上位の組織")
    r.point("organizationLinks", "org", "organizations", "組織", (POINT, REMOVE))
    for kind, to in _ITEMS.items():
        fixes = (POINT, REMOVE) if to not in (RECORDS, THINGS) else link
        r.point("organizationLinks", "item", to, ITEM_LABELS[kind], fixes, ("type", (kind,)), "label")
        if kind in (EVENT, THING, OBSERVATION, BUILDING):
            r.point("referenceLinks", "item", to, ITEM_LABELS[kind], fixes, ("type", (kind,)), "label")
        if kind in (OBSERVATION, BUILDING):
            r.point("eventLinks", "item", to, ITEM_LABELS[kind], fixes, ("type", (kind,)), "label")
    r.point("eventLinks", "item", "requests", "撮像依頼", link, ("type", ("request",)), "label")
    r.point("eventLinks", "event", "events", "イベント", (POINT, REMOVE))
    r.point("referenceLinks", "info", "references", "参考情報", (POINT, REMOVE))
    r.point("references", "areaId", "areas", "地域")
    r.point("imageReviews", "areaId", "areas", "地域", (POINT,))
    for place in r.directories.get("requests", ()):
        r.point(place, "namedAreaId", "areas", "地域", (POINT, CLEAR), ("status", FOLLOWED))
    r.point("areas", "parent", "areas", "上位の地域")
    r.point("areas", "category", "areaCategories", "カテゴリー")
    r.point("areaCategories", "parent", "areaCategories", "上位のカテゴリー")
    r.point("areaListItems", "list", "areaLists", "管理番号リスト", link)
    r.point("areaListItems", "areaId", "areas", "地域", (POINT, REMOVE))
    r.point("buildings", "category", "areaCategories", "用途")
    r.point("buildings3d", "building", "buildings", "建物", (POINT,))
    r.point("buildingAreas", "building", "buildings", "建物", (POINT, REMOVE))
    r.point("buildingAreas", "namedArea", "areas", "地域", (POINT, REMOVE))
    r.point("openings", "building", "buildings", "建物")
    r.point("sightTargets", "namedArea", "areas", "地域")
    r.point("sightTargets", "opening", "openings", "開口部")
    r.point("knowledgeLinks", "article", "knowledge", "記事", link)
    r.point("knowledgeLinks", "target", CLASSES, "分類", (POINT, REMOVE), ("targetKind", ("CLASS",)), "name")
    r.point("knowledgeLinks", "target", MEMBERS, "個体", (POINT, REMOVE), ("targetKind", ("MEMBER",)), "name")
    r.point("knowledgeFigures", "article", "knowledge", "記事", (POINT,))
    # (A version not approved yet may be of an article that is to be made.)
    r.point("knowledgeRevisions", "article", "knowledge", "記事", (), ("state", ("PUBLISHED",)))
    r.point("answers", "exercise", "exercises", "問題", (POINT,))
    r.point("satelliteModes", "satellite", "satellites", "衛星", (POINT, REMOVE))
    r.point("satelliteModes", "mode", "modes", "センサーモード", (POINT, REMOVE))
    r.point("stationLinks", "satellite", "satellites", "衛星", (POINT, REMOVE))
    r.point("stationLinks", "station", "stations", "地上局", (POINT, REMOVE))
    r.point("steps", "satellite", "satellites", "衛星", (POINT,))
    r.point("steps", "station", "stations", "地上局", (POINT,))
    for place in r.records:
        r.point(place, "memberId", MEMBERS, "個体")
        r.point(place, "buildingId", "buildings", "建物")
        r.point(f"parts:{place}"[:64], "recordId", RECORDS, "観測記録", link)
        r.said(place, "kind")
    r.said("individuals", "path")
    r.said("rules", "kind")
    r.said("references", "kind", PATH, (POINT, CLEAR))
    r.said("knowledgeFigures", "kind", PATH, (POINT, CLEAR))
    r.said("exercises", "kinds", PATHS, (POINT, CLEAR))
    r.said("answers", "kind")
    r.said("glossary", "kinds", ROOTS, (POINT, CLEAR))


__all__ = ["ALIGN", "CLASSES", "CLEAR", "Kinds", "MEMBERS", "NUMBER", "PATH", "PATHS", "POINT", "Place", "Pointer", "RECORDS", "REMOVE", "ROOTS", "Registry",
           "THINGS", "registry_of"]
