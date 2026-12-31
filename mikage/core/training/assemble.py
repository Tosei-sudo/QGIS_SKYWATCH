"""
練習用の設定ファイルを本番の設定ファイルから組み立てる (2026-12-16, tsudo
「練習モード用の設定ファイル作るのが滅茶苦茶面倒で、例えばArcGISサービスの差分
だけ定義したらそれっぽく設定ファイルになるようなツールとか作れない？」).

The production's settings file says, in `training.services`, which of its
ArcGIS services have a practice twin (`{ "<production URL>": "<practice
URL>" }`, a service or a layer: the longest that a URL starts with wins).
Each time 練習モード starts, the practice's settings file is made from the
production's as it is then (`assembled`): nothing else to write and keep in
step by hand.

* every URL under a service named is the practice's (any key, any depth);
* what only the production has is left out: 担当 (`roleGroups`), 利用者
  (`users`), 監査ログ (`auditLog`), 機能の使われ方 (`featureUse`) and
  `training` itself (the production's is what 練習モード reads);
* the image catalogs are left out: the production's `mode` training/both
  ones are shown while practising as with any practice (masters.py's
  with_practice_catalogs; "production" ones are the production's only);
* the files MIKAGE writes go into the practice's folder: the systems'
  request files (`requestExports[].folder`), 通報's file
  (`alertReports.file`) and 引き継ぎメモ's (`handover.file`);
* a path written relative to the production's file is made whole (the
  practice's file is in the practice's folder).

The services not named stay the production's: read while practising (the
taxonomy, the satellites, the places …), never written — the plugin refuses
its edits there (`edit_allowed`, qgis_io/network.py) but to the practice's
services and 判読の練習's results' table (the one production table written
while practising, as ever).
"""
from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

#: Left out of the practice's settings (the production's only; image catalogs: by their `mode`, masters.py).
LEFT_OUT = ("roleGroups", "configItem", "users", "auditLog", "featureUse", "training", "imageCatalogs")
#: What the left-out keys are, in Japanese (the file's head).
LEFT_OUT_NAMES = {"roleGroups": "担当", "configItem": "設定ファイルの配布", "users": "利用者", "auditLog": "監査ログ",
                  "featureUse": "機能の使われ方", "training": "練習モード", "imageCatalogs": "画像カタログ（mode で表示）"}
#: An ArcGIS service's root in a URL (…/rest/services/<folder/>name/FeatureServer).
_SERVICE = re.compile(r"^(https?://[^?#]*?/rest/services/[^?#]*?/(?:FeatureServer|MapServer|ImageServer|GPServer|GeocodeServer|"
                      r"VectorTileServer|SceneServer|NAServer|GeometryServer))(?=$|[/?#])", re.IGNORECASE)
_URL = re.compile(r"^https?://\S+$", re.IGNORECASE)


def clean(url: str) -> str:
    """A service's URL as compared: without spaces, a query or a closing slash."""
    return url.strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")


def services_of(value: Any, problems: list[str], at: str = "training.services") -> tuple[tuple[str, str], ...]:
    """`training.services` ({production: practice}) as pairs, the longest production URL first."""
    if value is None:
        return ()
    if not isinstance(value, dict):
        problems.append(f"{at} は {{ \"本番のサービスの URL\": \"練習用のサービスの URL\" }} で指定")
        return ()
    pairs: list[tuple[str, str]] = []
    for production, practice in value.items():
        if not isinstance(practice, str) or not _URL.match(production.strip()) or not _URL.match(practice.strip()):
            problems.append(f"{at} の「{production}」は本番と練習用の URL（http:// か https://）で指定")
            continue
        p, t = clean(production), clean(practice)
        if p.casefold() == t.casefold():
            problems.append(f"{at} の「{production}」は練習用が本番と同じ URL")
            continue
        pairs.append((p, t))
    return tuple(sorted(pairs, key=lambda pair: -len(pair[0])))


def _under(url: str, prefix: str) -> bool:
    """Whether `url` is `prefix` or below it (a whole step of the path: …/FeatureServer/1 is not under …/FeatureServer/12's)."""
    head = url[:len(prefix)]
    return head.casefold() == prefix.casefold() and (len(url) == len(prefix) or url[len(prefix)] in "/?#")


def replaced(url: str, services: Sequence[tuple[str, str]]) -> Optional[str]:
    """`url` on the practice's service (`services`: services_of's, the longest first); None when it is under none."""
    text = url.strip()
    for production, practice in services:
        if _under(text, production):
            return practice + text[len(production):]
    return None


def service_root(url: str) -> Optional[str]:
    """The ArcGIS service a URL is under (…/FeatureServer, without its layer), None when it is no ArcGIS service's."""
    found = _SERVICE.match(url.strip())
    return found.group(1) if found else None


@dataclass
class Assembled:
    """The practice's settings (a settings file's value) and what was done to make them."""
    value: dict
    #: How many URLs are the practice's now.
    replaced: int = 0
    #: The production's services still read (not named in training.services), in the order first met.
    kept: list[str] = field(default_factory=list)
    #: The keys left out (LEFT_OUT's the production had).
    left_out: list[str] = field(default_factory=list)
    #: The services named that no URL of the settings file is under (a name mistyped?).
    unused: list[str] = field(default_factory=list)

    def head(self, source: str) -> str:
        """The practice's settings file's head (// lines): what it is made of."""
        lines = [
            "練習モードの設定ファイル（MIKAGE が練習を始めるたびに本番の設定ファイルから組み立てる。手動で変更しても次回に上書きされる）",
            f"元: {source}",
            f"練習用のサービスに置き換えた URL: {self.replaced} 件（本番の training.services）",
        ]
        if self.kept:
            lines.append(f"本番のまま読み込むサービス（練習中は書き込みなし）: {len(self.kept)} 件")
            lines.extend(f"  {url}" for url in self.kept)
        if self.left_out:
            lines.append("除外したもの: " + "・".join(LEFT_OUT_NAMES.get(k, k) for k in self.left_out))
        return "\n".join(lines)


def assembled(production: dict, services: Sequence[tuple[str, str]], source: str, outputs: str) -> Assembled:
    """
    The practice's settings made from the production's (`production`, the
    value of the file read from `source`): its URLs under `services` the
    practice's, what only the production has left out, the files written into
    `outputs` (the practice's 出力 folder).
    """
    from .masters import made_whole

    value = made_whole(production, source) if source else copy.deepcopy(production)
    out = Assembled(value={})
    used: set[str] = set()
    kept: dict[str, None] = {}

    def walk(x: Any) -> Any:
        if isinstance(x, str):
            to = replaced(x, services)
            if to is not None:
                out.replaced += 1
                used.update(p for p, _t in services if _under(x.strip(), p))
                return to
            root = service_root(x)
            if root is not None:
                kept.setdefault(root, None)
            return x
        if isinstance(x, list):
            return [walk(v) for v in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    for key in LEFT_OUT:
        if key in value:
            out.left_out.append(key)
            value.pop(key)
    value = walk(value)
    _into(value, outputs)
    out.value = value
    out.kept = list(kept)
    out.unused = [p for p, _t in services if p not in used]
    return out


def _into(value: dict, outputs: str) -> None:
    """The files MIKAGE writes put into the practice's folder `outputs` (their names kept)."""
    systems = value.get("requestExports")
    for system in systems if isinstance(systems, list) else []:
        if isinstance(system, dict) and "folder" in system:
            system["folder"] = os.path.join(outputs, "撮像計画ファイル")
    for key, sub in (("alertReports", "通報"), ("handover", "引き継ぎ")):
        section = value.get(key)
        if not isinstance(section, dict) or "file" not in section:
            continue
        f = section["file"]
        path = f if isinstance(f, str) else f.get("path") if isinstance(f, dict) else None
        if not isinstance(path, str) or not path.strip():
            continue
        name = re.split(r"[\\/]", path.strip())[-1] or "file.txt"
        moved = os.path.join(outputs, sub, name)
        section["file"] = moved if isinstance(f, str) else {**f, "path": moved}


def _strings(x: Any) -> Iterable[str]:
    """Every text in a settings file's value (any depth)."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)


def unused_services(value: Any, services: Sequence[tuple[str, str]]) -> list[str]:
    """
    The settings file's problems with `training.services` (services_of's):
    a production service no URL of the file (but what is left out of the
    practice's) is under: nothing would be the practice's.
    """
    if not isinstance(value, dict) or not services:
        return []
    texts = [t.strip() for k, v in value.items() if k not in LEFT_OUT for t in _strings(v)]
    return [f"training.services の「{p}」は、この設定ファイルのどの URL にもなし（練習用に置き換えるものなし）"
            for p, _t in services if not any(_under(t, p) for t in texts)]


def edit_allowed(url: str, practice: Iterable[str], also: Iterable[str] = ()) -> bool:
    """
    Whether MIKAGE may write to `url` while practising on an assembled
    settings file: under one of the practice's services (`practice`, the
    training.services' values) or one of `also` (判読の練習's results' table).
    """
    text = url.strip()
    return any(_under(text, clean(p)) for p in [*practice, *also] if p)
