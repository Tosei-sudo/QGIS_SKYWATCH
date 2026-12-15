"""
練習モード in QGIS (core/training): where its files are, whether it is on,
the profile's settings kept aside meanwhile, and its server.

While it is on (`active()`), qgis_io/settings.py answers with the practice's
files: its settings file (written here, every service the practice server
on 127.0.0.1), its local GeoPackage, its offline work, its place cache, its
opened images and thumbnails, all under the profile's mikage/training. The
profile's settings that hold data rather than the screen's layout
(SAVED_KEYS: 担当 and whether they wait to be sent to `userRoles`, the 主たるチーム and 記録者名 likewise, the
reminders of shots, the request files' folder) are kept aside when it
starts and put back when it ends, and at the next start of the plugin after
QGIS stopped while practising (`recover`): nothing chosen while practising
reaches the production tables. MIKAGE 練習版 (core/edition.py) keeps nothing
aside: its settings are its own (mikage_training/…) and it never goes back
to a production.

The settings assembled from the production's (`training.services`,
core/training/assemble.py: `write_assembled`): written here like the
sample's, and while practising on them the plugin's edits go only to the
practice's services and 判読の練習's results' table (qgis_io/network.py's
edit guard, set by `begin` and taken away by `end`).

The masters only read (satellites, the taxonomy, places, …:
core/training/masters.py) may be the production's (`Production`), signed in
to with the production's `signIn` (written with them). So are the
production's image catalogs shown while practising (`imageCatalogs[].mode`,
`shown`): added to the settings as read (with the production's `signIn`),
never written.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from typing import Callable, Optional


from ..core import edition
from ..core.config import load_jsonc
from ..core.training.api import Assembled, assembled, edit_allowed, TrainingServer, masters, open_data, training_config
from . import network, qsettings

#: Whether practising (set when it starts, taken away when it ends: still there at a start, QGIS stopped while practising).
ACTIVE_KEY = "training/active"
#: The SAVED_KEYS' values when it started ({key: value or None}).
SAVED_KEY = "training/saved"
#: The practice server's last port (the data's URLs carry it: the same one again when it is free).
PORT_KEY = "training/port"
#: The profile's settings that are data (kept aside while practising, put back after).
SAVED_KEYS = ("roles", "rolesPending", "primaryTeam", "primaryTeamPending", "recorder", "recorderPending", "plan_reminders",
              "request_export_folder")
#: A base for the data made before the server has a port (moved to the server's when it starts: core/training/server.rebase).
NO_BASE = "http://127.0.0.1:0"


def folder() -> str:
    """The practice's folder in the QGIS user profile (mikage/training; mikage_training/training in MIKAGE 練習版)."""
    return qsettings.profile_folder("training")


@dataclass(frozen=True)
class TrainingFiles:
    """Where the practice keeps what it has (one folder, per QGIS profile: nobody else's practice mixes in)."""
    root: str

    @property
    def server(self) -> str:
        """The practice server's data (mock.sqlite, files/catalog/*.tif, basemap.tif)."""
        return os.path.join(self.root, "server")

    @property
    def config(self) -> str:
        return os.path.join(self.root, "config.training.jsonc")

    @property
    def gpkg(self) -> str:
        return os.path.join(self.root, "observations.gpkg")

    @property
    def offline(self) -> str:
        return os.path.join(self.root, "offline_work.sqlite")

    @property
    def place_cache(self) -> str:
        return os.path.join(self.root, "place_cache.sqlite")

    @property
    def opened_images(self) -> str:
        return os.path.join(self.root, "opened_images.json")

    @property
    def thumbnails(self) -> str:
        return os.path.join(self.root, "thumbnails")

    @property
    def outputs(self) -> str:
        """Where the practice's files go (撮像計画ファイル, 通報, the exports chosen): never a production folder."""
        return os.path.join(self.root, "出力")

    @property
    def basemap(self) -> str:
        return os.path.join(self.server, "basemap.tif")

    @property
    def progress(self) -> str:
        """チュートリアル's progress (kept when the practice data is made again)."""
        return os.path.join(self.root, "progress.json")

    @property
    def exercise_results(self) -> str:
        """判読の練習's tries on this computer (kept when the practice data is made again)."""
        return os.path.join(self.root, "exercise_results.json")

    @property
    def exercise_records(self) -> str:
        """判読の練習's answers being made (one exercise's at a time: emptied when an exercise starts)."""
        return os.path.join(self.root, "exercise_records.gpkg")

    @property
    def sample_images(self) -> str:
        """The sample's images as made (ids, times, ships: what チュートリアル points at)."""
        return os.path.join(self.server, "files", "catalog", "images.json")

    @property
    def images_drawn(self) -> str:
        """Written once the sample images are drawn as images (not the server's cartoons)."""
        return os.path.join(self.server, "images.drawn")

    def ready(self) -> bool:
        """Whether the sample is there (made the first time 練習モード starts)."""
        return all(os.path.exists(p) for p in (os.path.join(self.server, "mock.sqlite"), self.basemap, self.images_drawn))

    def created(self) -> Optional[int]:
        """When the sample was made (ms), None when it is not there."""
        path = self.sample_images
        try:
            return int(os.path.getmtime(path) * 1000)
        except OSError:
            return None


def files() -> TrainingFiles:
    return TrainingFiles(folder())


@dataclass
class TrainingSession:
    """練習モード while it is on."""
    files: TrainingFiles
    #: The settings file read while practising: the one written here, or the organisation's (`training.config`).
    config_source: str
    #: Whether it is the built-in sample on the plugin's own server.
    builtin: bool = True
    server: Optional[TrainingServer] = None
    started: float = field(default_factory=time.time)
    #: The production's settings file, as it was when practising started (its masters read meanwhile).
    production: Optional["Production"] = None
    #: The masters taken from it (core/training/settings.py's MASTERS' keys).
    from_production: tuple = ()
    #: The settings assembled from the production's (training.services; None: not assembled).
    assembled: Optional[Assembled] = None
    #: Assembled: where the plugin's edits may go (the practice's services, 判読の練習's results' table); () : anywhere.
    edits_to: tuple = ()

    @property
    def base(self) -> str:
        return self.server.base if self.server is not None else ""


_session: Optional[TrainingSession] = None


def active() -> Optional[TrainingSession]:
    """練習モード, while it is on (None in production)."""
    return _session


def shown(config, source: str):
    """
    The settings read from `source` (a PluginConfig) as they are used now:
    while practising on that file, every catalog of its own and, after them,
    the production's shown while practising (`mode` training or both, with
    the production's `signIn`; core/training/masters.with_practice_catalogs).
    """
    session = _session
    if session is None or source != session.config_source:
        return config
    production = session.production
    masters.with_practice_catalogs(config, production.value if production is not None else None,
                                   production.source if production is not None else "")
    return config


# ---- the sample ------------------------------------------------------------------------------------------


def prepare(f: TrainingFiles, reset: bool = False, cancelled: Callable[[], bool] = lambda: False,
            log: Callable[[str], None] = lambda _text: None) -> None:
    """
    The sample made (in a task: drawing its images takes a few seconds):
    the server's data and the images drawn over its cartoons, and the
    background map. `reset`: everything of the practice thrown away first
    (what was recorded while practising too).
    """
    if reset:
        clear(f)
    os.makedirs(f.root, exist_ok=True)
    store = open_data(f.server, NO_BASE, log=log)
    store.close()
    if cancelled():
        return
    from .training_images import draw_images

    draw_images(f.server, log=log, cancelled=cancelled)
    if cancelled():
        return
    with open(f.images_drawn, "w", encoding="utf-8") as out:
        out.write(time.strftime("%Y-%m-%d %H:%M:%S"))


def clear(f: TrainingFiles) -> None:
    """Everything of the practice thrown away (its data, its local records, its outputs); not its tutorial's progress nor its results."""
    keep = {os.path.basename(f.progress), os.path.basename(f.exercise_results)}
    if not os.path.isdir(f.root):
        return
    for name in os.listdir(f.root):
        if name in keep:
            continue
        path = os.path.join(f.root, name)
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


# ---- starting and ending ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Production:
    """The production's settings file (its value, where it was read from) and the masters to take from it."""
    value: dict
    source: str
    names: tuple


def write_config(f: TrainingFiles, base: str, files: str, production: Optional[Production] = None) -> tuple:
    """The practice's settings file written for the server at `base`; the masters taken from the production."""
    text = training_config(base, files, f.outputs)
    taken: list = []
    if production is not None and (production.names or masters.exercise_images(production.value)):
        own = load_jsonc(text)
        value, taken = masters.with_production(own, production.value, production.names,
                                               production.source, os.path.join(f.outputs, "撮像計画ファイル"))
        if value != own:
            read = f"{masters.names_text(taken)}は本番の設定ファイルから（読むだけ）" if taken else "パスの置き換えは本番の設定ファイルから"
            head = ("練習モードの設定ファイル（MIKAGE が練習を始めるたびに書き出す。手で直しても次に上書きされる）\n"
                    f"書き込む表はすべてこの PC の中の練習用サーバー。{read}")
            text = masters.config_text(value, head)
    with open(f.config, "w", encoding="utf-8") as out:
        out.write(text)
    return tuple(taken)


def write_assembled(f: TrainingFiles, production: Production, services) -> Assembled:
    """
    The practice's settings file assembled from the production's (`services`:
    training.services' pairs) and written where the sample's goes; what was
    done to make it.
    """
    os.makedirs(f.outputs, exist_ok=True)
    made = assembled(production.value, services, production.source, f.outputs)
    with open(f.config, "w", encoding="utf-8") as out:
        out.write(masters.config_text(made.value, made.head(production.source)))
    return made


def start_server(f: TrainingFiles, production: Optional[Production] = None) -> tuple[TrainingServer, tuple]:
    """
    The practice server started (on its last port when it is free) and the
    practice's settings file written for it (write_config: also the masters
    taken from the production).
    """
    try:
        port = int(qsettings.value(PORT_KEY, 0) or 0)
    except (TypeError, ValueError):
        port = 0
    server = TrainingServer(f.server)
    base = server.start(port)
    qsettings.set_value(PORT_KEY, server.port)
    os.makedirs(f.outputs, exist_ok=True)
    taken = write_config(f, base, server.files, production)
    return server, taken


def begin(session: TrainingSession) -> None:
    """
    練習モード on: the profile's data settings kept aside (and kept aside for a start after QGIS stopped meanwhile);
    MIKAGE 練習版's are its own, kept as they are.
    """
    global _session
    if not edition.training_only() and qsettings.value(ACTIVE_KEY, "") != "1":
        saved = {key: (qsettings.value(key) if qsettings.contains(key) else None) for key in SAVED_KEYS}
        qsettings.set_value(SAVED_KEY, json.dumps({k: (v if v is None or isinstance(v, (str, int, float, bool)) else str(v))
                                                   for k, v in saved.items()}, ensure_ascii=False))
        qsettings.set_value(ACTIVE_KEY, "1")
        qsettings.sync()
    _session = session
    edits_to = tuple(session.edits_to)
    network.set_edit_guard((lambda url: edit_allowed(url, edits_to)) if edits_to else None)


def end() -> Optional[TrainingSession]:
    """練習モード off: the profile's data settings back as they were, the server stopped; the session that ended."""
    global _session
    session, _session = _session, None
    network.set_edit_guard(None)
    if session is not None and session.server is not None:
        session.server.stop()
    put_back()
    return session


def put_back() -> bool:
    """The SAVED_KEYS back as before practising (False: nothing kept aside)."""
    if qsettings.value(ACTIVE_KEY, "") != "1":
        return False
    try:
        saved = json.loads(qsettings.value(SAVED_KEY, "{}") or "{}")
    except ValueError:
        saved = {}
    for key in SAVED_KEYS:
        value = saved.get(key) if isinstance(saved, dict) else None
        if value is None:
            qsettings.remove(key)
        else:
            qsettings.set_value(key, value)
    qsettings.remove(SAVED_KEY)
    qsettings.remove(ACTIVE_KEY)
    qsettings.sync()
    return True


def recover() -> bool:
    """At the plugin's start: QGIS stopped while practising, so what was kept aside comes back (True when it did)."""
    return put_back()
