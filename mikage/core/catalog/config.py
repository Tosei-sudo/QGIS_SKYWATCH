"""
Image catalogs (`imageCatalogs`): Esri layers whose features are images, as
the viewer reads them (catalog.ts `catalogOf`). The search, the similar
images build on this.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from ..classification import AS_WRITTEN, Classification, Words, words_of, words_problems
from ..util import is_name, is_number, is_record, is_url, layer_url
from .azimuth import AzimuthRule, azimuth_rules_of
from .images import ANY, image_patterns_of
from .thumbnail import FootprintLayer, ThumbnailPattern, footprint_layers_of, thumbnail_of

ROLE_LABELS = {"id": "画像 ID", "acquired": "撮像日時", "registered": "登録日時", "systemRegistered": "システム登録日時", "sensor": "センサー", "angle": "角度", "azimuth": "方位角",
               "securityLevel": "機密区分", "securityCategory": "情報の種類"}
#: Every role of `fields` (`source` and `keywords` may be several names).
FIELD_ROLES = ("id", "acquired", "registered", "systemRegistered", "sensor", "angle", "azimuth", "source", "keywords", "securityLevel",
               "securityCategory")
ANGLE_KINDS = ("offNadir", "incidence", "elevation")
#: `mode` (tsudo 2026-11-23): where a catalog is shown: 本番だけ (the default, as before), 練習モードだけ, or both.
MODES = ("production", "training", "both")
_LAYER = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)


@dataclass
class CatalogConfig:
    """One entry of `imageCatalogs`."""
    label: str
    url: str
    #: Attribute names by role; `source` is a list of names.
    fields: dict[str, Any]
    labels: dict[str, str] = field(default_factory=dict)
    columns: list[dict[str, str]] = field(default_factory=list)
    where: Optional[str] = None
    max_results: int = 500
    angle_kind: str = "offNadir"
    orbit_height: float = 600
    authcfg: Optional[str] = None
    #: The images of a record whose path is a folder, by sensor (`*` for the others); see images.py.
    image_patterns: dict[str, list[str]] = field(default_factory=dict)
    #: `imageFiles: false`: the catalog lists images whose files are elsewhere only (another system's raw data):
    #: no 「開く」, their observations recorded without the file (「ファイルなしで記録」); `fields.source` not needed.
    image_files: bool = True
    #: 「新着画像」 cards (tsudo, 2026-11-14): where an image's thumbnail is (a pattern, thumbnail.py); None: its footprint drawn instead.
    thumbnail: Optional["ThumbnailPattern"] = None
    #: The layers whose features over an image its card names (「写っている地物」).
    footprint_layers: list["FootprintLayer"] = field(default_factory=list)
    #: `mode`: shown in production only ("production", the default), while practising only ("training"), or in both
    #: (MODES). A practice-only one is shown in production to 判読練習の指導者 only (their exercises' images).
    mode: str = "production"
    #: `group` (tsudo 2026-12-02): the versions of one catalog (one with image files, one without, say) carry the same
    #: name: listed as one catalog, an image in several of them (the same `fields.id`) once (core/catalog/cross.py).
    group: Optional[str] = None
    #: `crossSearch: false`: left out of 「すべてのカタログ」 (a very slow catalog, or one of very many images).
    cross_search: bool = True
    #: `azimuthRules`: the images whose 方位角 in the catalog is not right (left out, or degrees added: azimuth.py).
    azimuth_rules: tuple[AzimuthRule, ...] = ()
    #: How it says its images' 機密区分: `fields.securityLevel`・`securityCategory`, and `securityLevel` (an outside catalog's
    #: 対比表, and the 区分 of an image without one).
    words: Words = AS_WRITTEN

    @property
    def says_level(self) -> bool:
        """Whether an image's 機密区分 is this catalog's to say (a column, or one level for all of it); else its table's."""
        return bool(self.words.columns or self.words.default)

    def label_of(self, role: str) -> str:
        """The heading of a role: the settings file's `labels`, else the viewer's default."""
        return self.labels.get(role) or ROLE_LABELS[role]

    @property
    def patterns_by_sensor(self) -> bool:
        """Whether `image_patterns` go by sensor (its other names, `satelliteAliases`, are to be known then)."""
        return any(sensor != ANY for sensor in self.image_patterns)

    @property
    def keyword_fields(self) -> list[str]:
        """
        The attributes 「フリーワード」 looks in: `fields.keywords` and the
        image id (`fields.id`, always: tsudo 2026-11-18 「フリーワード検索に、
        無条件で画像 ID を含める」); empty: no free word search.
        """
        image_id = self.fields.get("id")
        named = [image_id] if isinstance(image_id, str) and image_id else []
        return list(dict.fromkeys([*(self.fields.get("keywords") or []), *named]))

    def keyword_labels(self) -> list[str]:
        """The headings of `keyword_fields`: a role's or a column's heading, else the attribute name."""
        roles = {self.fields[r]: self.label_of(r) for r in ROLE_LABELS if isinstance(self.fields.get(r), str)}
        columns = {c["field"]: c["label"] for c in self.columns}
        return [columns.get(n) or roles.get(n) or n for n in self.keyword_fields]


def catalog_now(catalogs: Sequence[CatalogConfig], catalog: CatalogConfig) -> Optional[CatalogConfig]:
    """
    A catalog as the settings file says now, among those read from it last (`catalogs`): itself, else the one of the
    same layer and name; None when there is none. What is kept of a catalog across a reading of the settings file
    (a list, a card) is put to today's by it: its `imagePatterns` and `fields` may have changed.
    """
    found = next((c for c in catalogs if c is catalog), None)
    return found or next((c for c in catalogs if c.url == catalog.url and c.label == catalog.label), None)


def _map_keywords(problems: list[str], at: str, fields: dict, mapped: dict[str, Any]) -> None:
    """「フリーワード」: the text attributes a word typed is looked for in (partly; a name or several)."""
    # 「フリーワード」: the text attributes a word typed is looked for in (partly; a name or several).
    keywords = fields.get("keywords")
    if keywords is not None and keywords != "" and keywords != []:
        names = keywords if isinstance(keywords, list) else [keywords]
        good = [n for n in names if is_name(n)]
        if len(good) < len(names):
            problems.append(f"{at} の fields.keywords は属性名（英数字と _）か、その配列で指定")
        if good:
            mapped["keywords"] = list(dict.fromkeys(good))


def _columns_of(value: Any, problems: list[str], at: str) -> list[dict[str, str]]:
    """`columns`: the attributes shown besides, each with its heading."""
    extra: list[dict[str, str]] = []
    columns = value.get("columns")
    if isinstance(columns, list):
        for i, c in enumerate(columns):
            name = c if isinstance(c, str) else c.get("field") if is_record(c) else None
            if not is_name(name):
                problems.append(f'{at} の columns[{i}] は属性名か {{ "field", "label" }} で指定')
                continue
            heading = c["label"] if is_record(c) and isinstance(c.get("label"), str) and c["label"] else name
            extra.append({"field": name, "label": heading})
    elif "columns" in value:
        problems.append(f"{at} の columns は配列で指定")
    return extra


def catalog_of(value: Any, problems: list[str], index: int) -> Optional[CatalogConfig]:
    """The catalog of one `imageCatalogs` entry; None (the reason in `problems`) when it cannot be used."""
    at = f"imageCatalogs[{index}]"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    url = value.get("url")
    if not is_url(url) or not _LAYER.search(url.split("?", 1)[0]):
        problems.append(f"{at} の url は …/FeatureServer/0 のようなレイヤーの URL で指定")
        return None
    fields = value.get("fields")
    if not is_record(fields):
        problems.append(f"{at} に fields（属性名の対応）なし")
        return None
    mapped: dict[str, Any] = {"source": []}
    for role in ("id", "acquired", "registered", "systemRegistered", "sensor", "angle", "azimuth", "securityLevel", "securityCategory"):
        name = fields.get(role)
        if name is None or name == "":
            continue
        if is_name(name):
            mapped[role] = name
        else:
            problems.append(f"{at} の fields.{role} は属性名（英数字と _）で指定")
    files = value.get("imageFiles", True)
    if not isinstance(files, bool):
        problems.append(f"{at} の imageFiles は true か false で指定（false: 画像ファイルなしのカタログ）")
        files = True
    if files:
        sources = fields.get("source") if isinstance(fields.get("source"), list) else [fields.get("source")]
        mapped["source"] = [s for s in sources if is_name(s)]
        if not mapped["source"]:
            problems.append(f"{at} に fields.source（COG の URL かローカルパスの入った属性名）なし"
                            "（画像ファイルなしのカタログなら imageFiles: false）")
            return None
    _map_keywords(problems, at, fields, mapped)

    headings: dict[str, str] = {}
    labels = value.get("labels")
    if is_record(labels):
        for role in ROLE_LABELS:
            if isinstance(labels.get(role), str) and labels[role]:
                headings[role] = labels[role]
    extra = _columns_of(value, problems, at)
    angle_kind, height = value.get("angleKind"), value.get("orbitHeight")
    if "angleKind" in value and angle_kind not in ANGLE_KINDS:
        problems.append(f"{at} の angleKind は {' / '.join(ANGLE_KINDS)} のいずれかで指定")
    if "orbitHeight" in value and not (is_number(height) and height > 0):
        problems.append(f"{at} の orbitHeight は衛星の高度（km）で指定")
    mode = value.get("mode", "production")
    if mode not in MODES:
        problems.append(f"{at} の mode は production（本番だけ）・training（練習モードだけ）・both（両方）のいずれかで指定")
        mode = "production"
    group = value.get("group")
    if group is not None and not (isinstance(group, str) and group.strip()):
        problems.append(f"{at} の group は同じカタログの版どうしで同じ名前（文字列）で指定")
        group = None
    elif group is not None and not mapped.get("id"):
        problems.append(f"{at} の group は fields.id（画像 ID の属性名）があるときだけ使用可能（版どうしの同じ画像を画像 ID で見分けるため）")
        group = None
    cross = value.get("crossSearch", True)
    if not isinstance(cross, bool):
        problems.append(f"{at} の crossSearch は true か false で指定（false: 「すべてのカタログ」の検索に含めない）")
        cross = True
    patterns = image_patterns_of(value["imagePatterns"], problems, f"{at}.imagePatterns") if "imagePatterns" in value else {}
    thumbnail = thumbnail_of(value.get("thumbnail"), problems, f"{at}.thumbnail")
    footprint_layers = footprint_layers_of(value.get("footprintLayers"), problems, f"{at}.footprintLayers")
    words = words_of(value.get("securityLevel"), problems, f"{at}.securityLevel", mapped.get("securityLevel", ""), mapped.get("securityCategory", ""))
    label, where, most = value.get("label"), value.get("where"), value.get("maxResults")
    return CatalogConfig(
        label=label if isinstance(label, str) and label else f"カタログ {index + 1}",
        url=layer_url(url),
        fields=mapped,
        labels=headings,
        columns=extra,
        where=where.strip() if isinstance(where, str) and where.strip() else None,
        max_results=min(most, 5000) if isinstance(most, int) and not isinstance(most, bool) and most > 0 else 500,
        angle_kind=angle_kind if angle_kind in ANGLE_KINDS else "offNadir",
        orbit_height=height if is_number(height) and height > 0 else 600,
        image_patterns=patterns,
        image_files=files,
        thumbnail=thumbnail,
        footprint_layers=footprint_layers,
        mode=mode,
        group=group.strip() if group else None,
        cross_search=cross,
        azimuth_rules=azimuth_rules_of(value, mapped, problems, at),
        words=words,
    )


def level_word_problems(catalogs: Iterable[CatalogConfig], classification: Classification) -> list[str]:
    """The catalogs' `securityLevel` beside `classification` (read apart, so looked at once both are)."""
    return [p for c in catalogs for p in words_problems(classification, c.words, f"imageCatalogs「{c.label}」の securityLevel")]
