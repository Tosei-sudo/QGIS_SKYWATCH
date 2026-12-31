"""
新着画像（ブラウザ） (tsudo, 2026-12-12): MIKAGE's side of the screen 「新着画像」 of the
統合データ分析 page (core/feed.py has the screen's addresses; this gives it QGIS).

* The page's requests come in threads of the page's server. What reads the
  servers (the query of a search, the images found that a card needs, the
  files, the features over an image, the thumbnails; the page reads the
  catalogs itself, core/feed.py) runs there, as in a task; what touches QGIS (opening layers,
  the map, the docks, the areas of interest) is handed to QGIS's main thread
  (`MainThread`) and waited for a while.
* 「MIKAGE で開く」 opens as the 通知 dock's 新着画像 used to (its folder dialog, a
  scene of a joined image opening the joined image, an image open already
  chosen rather than added again, the pyramids), then QGIS comes in front at
  the image; with 「前の画像を閉じる」 the images opened from the page before close.
  The map is put in the image's CRS and turned as the catalog dock's 「投影法を画像に
  合わせる」・「向き」 say, as when it opens there (tsudo 2026-12-22: 「Webから画像開くと、
  回転しなかったりする」).
  An image of a catalog without image files goes to 観測記録's image list
  without its file (「ファイルなしで記録」).
* 「MIKAGE の地図に表示」: QGIS in front, its map at the image's footprint (flashed).
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Optional

from qgis.core import QgsCoordinateReferenceSystem, QgsMapLayer, QgsProject, QgsRectangle, QgsWkbTypes
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QApplication

from ..core import edit_stamp, errors
from ..core import time_display
from ..core.catalog.api import PathError
from ..core.catalog.api import saved_areas as saved_area_list
from ..core.esri import EsriError
from ..core.feed import Feed, FeedError, FeedStore, org_lines
from ..core.feed_areas import NAMES, choices, gone, interest_choices, interest_shape, list_choices, list_shape, polygon, saved_choices
from ..core.interests import section_lines
from ..core.named_areas import read_shapes
from ..qgis_io import layer_changes, settings
from ..qgis_io.area_lists_io import union_rings
from ..qgis_io.catalog_io import (
    Cancelled, add_or_choose, close_layers, footprint, layer_area, listed_record, mark_scene, open_joined, open_located, open_record,
    record_files,
)
from ..qgis_io.closing import delete_later
from ..qgis_io.geometry import fit_map
from ..qgis_io.image_joins_io import head_of, joined_image, keeper_of, missing_scenes, units_of
from ..qgis_io.network import on_main_thread
from ..qgis_io.open_ahead import Ahead, Ask, far_ones
from ..qgis_io.overviews_io import queue as overview_queue
from ..qgis_io.prefs import images as image_prefs
from ..qgis_io.thumbnails import cache_path, cached, fetch, prune
from .docks import plain_tip

TITLE = "新着画像"
#: How long a request of the page waits for QGIS to do what it asked (a folder dialog may be open meanwhile).
WAIT_S = 20
#: A 管理番号リスト's areas read for a search kept this long (searched again every few minutes).
LIST_SHAPES_S = 600
#: The layer kinds the 範囲「レイヤー」 offers.
_LAYER_KINDS = {QgsWkbTypes.GeometryType.PolygonGeometry: "polygon", QgsWkbTypes.GeometryType.LineGeometry: "line",
                QgsWkbTypes.GeometryType.PointGeometry: "point"}


class MainThread(QObject):
    """Runs work on QGIS's main thread for a thread of the page's server, and waits for it."""

    asked = pyqtSignal(object)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.asked.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _run(job: Callable[[], None]) -> None:
        job()

    def call(self, work: Callable[[], Any], wait: float = WAIT_S, late: Any = None) -> Any:
        """`work()`'s value (its exception raised here); `late` when QGIS has not done it within `wait` seconds (it still will)."""
        if on_main_thread():
            return work()
        done = threading.Event()
        box: dict[str, Any] = {}

        def job() -> None:
            try:
                box["value"] = work()
            except BaseException as error:  # noqa: BLE001 (raised again in the asking thread)
                box["error"] = error
            finally:
                done.set()

        self.asked.emit(job)
        if not done.wait(wait):
            return late
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def later(self, work: Callable[[], Any]) -> None:
        """`work()` on the main thread, not waited for."""
        if on_main_thread():
            work()
        else:
            self.asked.emit(work)


def _colored(lines: list) -> list:
    """Each line's colour as #rrggbb (the settings may name it as Qt does, 「pink」), the page draws it so; a key kept."""
    out = []
    for line in lines:
        if isinstance(line, tuple) and line[1]:
            color = QColor(line[1])
            out.append((line[0], color.name() if color.isValid() else None, *line[2:]))
        else:
            out.append(line)
    return out


def bring_to_front(window) -> None:
    """QGIS's window in front (out of the taskbar when minimised; on Windows its button flashes when it may not come)."""
    if window is None:
        return
    if window.isMinimized():
        window.showNormal()
    window.raise_()
    window.activateWindow()
    QApplication.alert(window, 0)


class FeedWeb:
    """
    What core/feed.py needs of QGIS (FeedEnv) for a plugin: its catalogs and
    client, the person's and the shared areas of interest, the files, the
    thumbnails, and the commands. `feed`: the page's addresses.
    """

    def __init__(self, iface, context, interests=None, org_areas=None, store_path: Optional[str] = None, area_lists=None):
        self.iface, self.context = iface, context
        #: 個人の関心地域・地点 and 共有の関心地域 (named on the cards first, and searched over), None without.
        self.interests, self.org_areas = interests, org_areas
        #: 管理番号リスト (qgis_io/area_lists_io.AreaListBook) to search over, None without.
        self.area_lists = area_lists
        #: The image catalog dock's 「保存した範囲」 read again (set by the plugin): an area saved from the page.
        self.saved_areas_changed: Optional[Callable[[], None]] = None
        self._list_shapes: dict[tuple, tuple[float, Optional[dict], str]] = {}
        #: The 「観測記録」 dock (set by the plugin): the images of a catalog without image files go there.
        self.observations: Optional[Callable[[], Any]] = None
        #: The image catalog dock (set by the plugin): its 「投影法を画像に合わせる」・「向き」 turn the map for the images opened here too.
        self.catalog: Optional[Callable[[], Any]] = None
        #: The image catalog dock's folder dialog and its choice of a record's images (set by the plugin).
        self.choose_folder: Optional[Callable[[str], Optional[str]]] = None
        self.choose_images = None
        self.main = MainThread()
        #: The layers opened from the page last with 「前の画像を閉じる」 (their ids).
        self.last_opened: list[str] = []
        self.thumbnail_folder = settings.thumbnail_folder()
        self._written = 0
        self.feed = Feed(self, FeedStore(store_path or os.path.join(settings.profile_folder(), "feed.sqlite")))

    def close_down(self) -> None:
        """The plugin unloaded (the page's server stops with features/analysis.py)."""
        self.observations = self.catalog = self.choose_folder = self.choose_images = self.saved_areas_changed = None
        delete_later(self.main)

    # ---- what the feed reads (a thread of the page's server) ---------------------------------------

    def ready(self) -> Optional[str]:
        if self.context.loading:
            return "MIKAGE が設定ファイルを読み込み中（しばらく待って更新）"
        return None

    def catalogs(self) -> list:
        return list(self.context.config.image_catalogs)

    def client(self):
        return self.context.esri()

    def done_source(self):
        return self.context.config.image_done

    def review_source(self):
        return self.context.config.image_reviews

    def user(self) -> str:
        return edit_stamp.user_name()

    def files(self, record, catalog, cancelled):
        try:
            return record_files(record, catalog, list(self.context.config.path_mappings), self.context.names_to_match(), cancelled)
        except PathError as error:
            raise FeedError(str(error)) from None

    def observation_store(self):
        """The store 観測記録 records to now (its counts on the cards); None for this PC's own store or none."""
        stores = list(self.context.config.observation_stores)
        if not stores:
            return None
        dock = self.observations() if self.observations else None
        if dock is None:
            return stores[0]

        def current():
            chosen = getattr(dock, "store_set", None)
            return ("set", chosen.config) if chosen is not None else ("none", None)

        kind, config = self.main.call(current, late=("none", None))
        return config if kind == "set" else stores[0]

    def thumbnail(self, address: str) -> Optional[bytes]:
        folder = self.thumbnail_folder
        path = cached(folder, address)
        if path is None:
            try:
                path = fetch(folder, address, settings.auth_for(address))
            except (errors.Failed, EsriError) as error:
                raise FeedError(f"サムネイルは取得不可（{error}）") from error
            self._written += 1
            if self._written % 50 == 0:
                prune(folder)
        try:
            with open(path or cache_path(folder, address), "rb") as f:
                return f.read()
        except OSError:
            return None

    def _want(self) -> None:
        for book in (self.interests, self.org_areas):
            if book is not None:
                self.main.later(book.want)

    def sections(self, geometry: Optional[dict]) -> list[tuple[str, list]]:
        """「写っている地物」 before the catalog's layers: the person's own items over the image, then the shared areas of interest."""
        self._want()
        return self.main.call(lambda: self._sections(geometry), late=[]) or []

    def _sections(self, geometry: Optional[dict]) -> list[tuple[str, list]]:
        out: list[tuple[str, list]] = []
        book = self.interests
        if book is not None and book.settings is not None:
            label = book.settings.label
            if book.items is None:
                out.append((label, [f"取得に失敗: {book.failure}" if book.failure and not book.loading else "取得中…"]))
            elif geometry is not None:
                found = book.over(geometry)
                out.append((f"{label}（{len(found)} 件）", _colored(section_lines(found)) or ["なし"]))
            else:
                out.append((label, []))
        org = self.org_areas
        if org is not None and org.settings is not None:
            label = org.settings.label
            if org.list is None:
                out.append((label, [f"取得に失敗: {org.failure}" if org.failure and not org.loading else "取得中…"]))
            elif org.interest_areas():
                if geometry is not None:
                    found = org.over(geometry)
                    out.append((f"{label}（{len(found)} 件）", _colored(org_lines(found, org.categories)) or ["なし"]))
                else:
                    out.append((label, []))
        return out

    # ---- the areas to search over (core/feed_areas.py) ----------------------------------------------

    def _books(self) -> list[tuple[str, Any, Callable[[Any], Any]]]:
        """The books of the areas chosen by name: (kind, book, its items read or None)."""
        out = []
        if self.org_areas is not None:
            out.append(("region", self.org_areas, lambda b: b.interest_areas() if b.list is not None else None))
        if self.interests is not None:
            out.append(("interest", self.interests, lambda b: b.items))
        if self.area_lists is not None:
            out.append(("list", self.area_lists, lambda b: b.lists))
        return out

    @staticmethod
    def _set_up(kind: str, book) -> bool:
        return (book.sources if kind == "list" else book.settings) is not None

    def areas(self) -> dict[str, Any]:
        """What the 範囲 box offers now (a book not read yet is asked to read, and named `pending`)."""
        return self.main.call(self._areas, late=None) or choices(pending=["region", "interest", "list", "layer"])

    def _areas(self) -> dict[str, Any]:
        kinds: dict[str, Any] = {"saved": saved_choices(image_prefs.saved_areas()), "layer": self._layers(),
                                 "pending": [], "failures": {}, "labels": {}}
        for kind, book, read in self._books():
            if not self._set_up(kind, book):
                continue
            items = read(book)
            if items is None:
                book.want()
                kinds[kind] = []
                if book.loading or not book.failure:
                    kinds["pending"].append(kind)
                else:
                    kinds["failures"][kind] = book.failure
                continue
            if kind == "region":
                names = {c.id.casefold(): c.name for c in book.categories}
                kinds[kind] = sorted(({"id": a.key, "name": a.name, "category": names.get((a.category or "").casefold(), "")} for a in items),
                                     key=lambda a: a["name"].casefold())
            elif kind == "interest":
                kinds[kind] = interest_choices(items)
            else:
                kinds[kind] = list_choices(items)
            if kind != "list":
                kinds["labels"][kind] = book.settings.label
        return choices(**kinds)

    @staticmethod
    def _layers() -> list[dict[str, Any]]:
        """QGIS's vector layers with points, lines or polygons, in the order of the layer panel."""
        root = QgsProject.instance().layerTreeRoot()
        out = []
        for node in root.findLayers():
            layer = node.layer()
            if layer is None or layer.type() != QgsMapLayer.LayerType.VectorLayer or not layer.isSpatial():
                continue
            kind = _LAYER_KINDS.get(layer.geometryType())
            if kind is None:
                continue
            out.append({"id": layer.id(), "name": layer.name(), "geometry": kind, "selected": layer.selectedFeatureCount()})
        return out

    def _items_of(self, kind: str, label: str) -> Any:
        """A book's items, read first when they are not (waited for a while); FeedError when they cannot be."""
        book, read = next(((b, r) for k, b, r in self._books() if k == kind), (None, None))
        if book is None or not self._set_up(kind, book):
            raise FeedError(f"設定ファイルに{label}なし")
        deadline = time.monotonic() + WAIT_S
        while True:
            items, failure = self.main.call(lambda: self._state_of(book, read), late=(None, ""))
            if items is not None:
                return items
            if failure:
                raise FeedError(f"{label}の取得に失敗: {failure}")
            if time.monotonic() > deadline:
                raise FeedError(f"{label}を取得中（しばらく待って更新）")
            if on_main_thread():  # (the tests: the reading finishes in QGIS's events)
                QApplication.processEvents()
                time.sleep(0.02)
            else:
                time.sleep(0.25)

    @staticmethod
    def _state_of(book, read) -> tuple[Any, str]:
        items = read(book)
        if items is None:
            book.want()
            return None, "" if book.loading or not book.failure else book.failure
        return items, ""

    def shape(self, area: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """The shape of the area chosen, read now (the saved one, the layer's features as they are now…)."""
        kind, notes = area["kind"], []
        if kind == "saved":
            found = self.main.call(lambda: saved_area_list.find(image_prefs.saved_areas(), area["id"]))
            shape = polygon(found.rings) if found is not None else None
        elif kind == "region":
            shape = self._region_shape(area)
        elif kind == "interest":
            items = self._items_of(kind, self.main.call(lambda: self.interests.settings.label) if self.interests else NAMES[kind])
            found = next((i for i in items if i.id == area["id"]), None)
            shape = interest_shape(found) if found is not None else None
        elif kind == "list":
            shape, note = self._list_shape(area)
            notes += [note] if note else []
        else:
            return self._layer_shape(area), []
        if shape is None:
            raise FeedError(gone(area))
        return shape, notes

    def _region_shape(self, area: dict[str, Any]) -> Optional[dict[str, Any]]:
        self._items_of("region", NAMES["region"])
        org = self.org_areas
        found = self.main.call(lambda: (org.find(area["id"]), org.settings, org.list), late=(None, None, None))
        hit, s, lst = found
        if hit is None or not hit.active:
            return None
        rings = hit.rings
        if rings is None and hit.oid is not None and s is not None and lst is not None:
            rings = read_shapes(self.context.esri(), s.areas, [hit.oid], None, lst.oid_field).get(hit.oid)
        return polygon(rings or [])

    def _list_shape(self, area: dict[str, Any]) -> tuple[Optional[dict[str, Any]], str]:
        lists = self._items_of("list", NAMES["list"])
        found = next((x for x in lists if x.id == area["id"]), None)
        if found is None:
            return None, ""
        key = tuple(i.upper() for i in found.ids)
        kept = self._list_shapes.get(key)
        if kept is not None and time.time() - kept[0] < LIST_SHAPES_S:
            return kept[1], kept[2].replace("{name}", found.name)
        named = self.main.call(lambda: self.area_lists.named)
        if named is None:
            raise FeedError("地名のレイヤーが未設定（管理者に連絡: namedAreas）［E703］")
        shape, note, problem = list_shape(self.context.esri(), named, found, lambda shapes: polygon(union_rings(shapes)))
        if problem:
            raise FeedError(problem)
        self._list_shapes[key] = (time.time(), shape, note.replace(f"「{found.name}」", "「{name}」"))
        return shape, note

    def _layer_shape(self, area: dict[str, Any]) -> dict[str, Any]:
        def read():
            layer = QgsProject.instance().mapLayer(area["id"])
            if layer is None:
                return None, False
            return layer_area(layer, area.get("selectedOnly") is True), True

        shape, there = self.main.call(read, late=(None, True))
        if not there:
            raise FeedError(gone(area))
        if shape is None:
            why = "選択した地物なし" if area.get("selectedOnly") else "形のある地物なし"
            raise FeedError(f"レイヤー「{area.get('name') or area['id']}」に検索可能な形なし（{why}）")
        return shape

    def save_area(self, name: str, rings: list) -> dict[str, Any]:
        """An area drawn on the page kept in 保存した範囲 (the image catalog's, this PC's), the dock's list read again."""
        def save():
            areas, area = saved_area_list.add_area(image_prefs.saved_areas(), name, rings, time_display.now_text())
            image_prefs.set_saved_areas(areas)
            if self.saved_areas_changed is not None:
                self.saved_areas_changed()
            return area

        try:
            area = self.main.call(save)
        except ValueError as error:
            raise FeedError(str(error)) from None
        if area is None:
            raise FeedError("QGIS の応答なし（しばらく待って再度実行）")
        return saved_choices([area])[0]

    # ---- how the map is turned for the images opened (the image catalog dock's own settings) -----------

    def view(self) -> Optional[tuple[str, bool]]:
        return self.main.call(lambda: (image_prefs.map_orientation(), image_prefs.match_crs()), late=None)

    def set_view(self, orientation: Optional[str], match: Optional[bool]) -> None:
        dock = self.catalog() if self.catalog else None
        if dock is not None:
            self.main.call(lambda: dock.set_map_view(orientation, match))

    # ---- what the cards do (QGIS's main thread) ------------------------------------------------------

    def command(self, name: str, catalog, record, extra: dict) -> dict:
        if name == "map":
            return self.main.call(lambda: self.see_on_map(record), late={"message": "MIKAGE で表示中"})
        if name == "record":
            return self.main.call(lambda: self.record_without_files([(catalog, record)]), late={"message": "MIKAGE で記録の準備中"})
        located, files = extra.get("located"), extra.get("files")
        close_previous = bool(extra.get("closePrevious"))
        if located is not None:
            used = self._read_ahead([Ask(catalog, record, located, files)])
            return self.main.call(used(lambda: self._together(lambda: self._shown(self.open_files(catalog, record, located, files), close_previous))),
                                  late={"message": "MIKAGE で画像を読み込み中"})
        scenes = self._scenes([(catalog, record)])
        used = self._read_ahead([Ask(catalog, r) for _c, _join, rs in self._units([(catalog, record)], scenes) for r in rs])
        return self.main.call(used(lambda: self._together(lambda: self._shown(self.open_images([(catalog, record)], scenes), close_previous))),
                              late={"message": "MIKAGE で画像を読み込み中（フォルダの選択などは QGIS の画面で実行）"})

    def _read_ahead(self, asks: list) -> Callable[[Callable[[], Any]], Callable[[], Any]]:
        """
        Images over the network found and opened here, in the thread of the page's server (qgis_io/open_ahead.py), not on
        the main one; what makes the main thread's work use them.
        """
        config = self.context.config
        names = self.context.names_to_match()  # (for the main thread's work too, on this PC's files)
        asks = [] if on_main_thread() else far_ones(asks, config.path_mappings)
        if not asks:
            return lambda work: work
        ahead = Ahead()
        ahead.read(asks, config.path_mappings, names)

        def used(work: Callable[[], Any]) -> Callable[[], Any]:
            def run() -> Any:
                with ahead.used():
                    return work()

            return run

        return used

    def _scenes(self, pairs: list) -> dict:
        """The scenes of joined images (結合画像) the records belong to, read here when the keeper does not know them yet."""
        keeper = self.main.call(lambda: keeper_of(self.context))
        records = [r for _c, r in pairs]
        ids = [(r.id or "").strip() for r in records if (r.id or "").strip()]
        if not ids or keeper is None:
            return {}
        if not keeper.shared and not keeper.fresh(ids):
            keeper.lookup(ids)  # (this PC's file: at once)
        if keeper.fresh(ids) and not missing_scenes(keeper, records, {}):
            return {}
        client, out = self.context.esri(), {}
        for c, r in pairs:
            out.update(keeper.scenes_for(client, c, [r]))
        self.main.later(keeper.changed.emit)
        return out

    def _problems(self, problems: list) -> None:
        if problems:
            self.iface.messageBar().pushWarning(TITLE, plain_tip(" / ".join(problems)))

    @staticmethod
    def _together(work: Callable[[], Any]) -> Any:
        """The images opened and those before closed as one change of layers (観測記録 follows once: qgis_io/layer_changes.py)."""
        with layer_changes.together():
            return work()

    def open_images(self, pairs: list, scenes: dict) -> list:
        """The images opened as raster layers (a scene of a joined image: the joined image), those without files listed in 観測記録."""
        layers: list = []
        problems: list[str] = []
        units = self._units(pairs, scenes)
        without = [(c, join, rs) for c, join, rs in units if not c.image_files]
        for c, join, rs in units:
            if c.image_files and self._open_unit(join, rs, c, layers, problems) is Cancelled:
                break
        if without:
            self._list_without(without, problems)
        self._problems(problems)
        return layers

    def _units(self, pairs: list, scenes: dict) -> list:
        """(catalog, joined image or None, its records) for the records of catalogs, each joined image once."""
        keeper = keeper_of(self.context)
        by_catalog: dict[int, tuple] = {}
        for c, r in pairs:
            by_catalog.setdefault(id(c), (c, []))[1].append(r)
        return [(c, join, rs) for c, rs_of in by_catalog.values() for join, rs in units_of(keeper, rs_of, scenes) if rs]

    def _open_unit(self, join, rs, catalog, layers: list, problems: list):
        record = rs[0] if join is None else head_of(join, rs)
        config = self.context.config
        try:
            if join is None:
                opened = open_record(record, catalog, config.path_mappings, self.choose_folder or (lambda m: None), self.choose_images,
                                     problems, names=self.context.known_names())
            else:
                opened = open_joined(join, rs, catalog, config.path_mappings, self.choose_folder or (lambda m: None), self.choose_images,
                                     problems, names=self.context.known_names())
        except Cancelled:
            return Cancelled
        except PathError as error:
            problems.append(str(error))
            return None
        opened, there = add_or_choose(opened, record)
        overview_queue.request(opened, config.overviews, self.iface.messageBar())
        layers += opened + there
        return None

    def open_files(self, catalog, record, located, files: Optional[list]) -> list:
        """Some files of an image found already (the card's 「画像ファイル」 checked): opened like 「開く」."""
        problems: list[str] = []
        opened: list = []
        try:
            opened = open_located(record, catalog, located, files, problems)
        except PathError as error:
            problems.append(str(error))
        join = keeper_of(self.context).of((record.id or "").strip())
        if join is not None and opened:
            # A scene of a joined image as read: its files the joined image's (its records on that image).
            for layer in opened:
                mark_scene(layer, join.id, record.id.strip())
            record = head_of(join, [record])
        if opened:
            added, there = add_or_choose(opened, record)
            overview_queue.request(added, self.context.config.overviews, self.iface.messageBar())
            opened = added + there
        self._problems(problems)
        return opened

    def _list_without(self, without: list, problems: list) -> Optional[str]:
        """
        Images (their catalog, joined image and records) in 観測記録's list without their files, the map turned for the
        first as 「向き」 says: what it did ("" for nothing); None when none could be listed.
        """
        listed = [(c, rs[0] if join is None else head_of(join, rs), image) for c, join, rs in without
                  for image in (listed_record(rs[0]) if join is None else joined_image(join, rs),) if image is not None]
        dock = self.observations() if self.observations else None
        if not listed or dock is None or dock.list_catalog_images([image for _c, _r, image in listed]) is None:
            problems.append(f"ファイルのない画像 {len(without)} 件の観測記録への追加に失敗（画像 ID か記録の保存先なし）")
            return None
        catalog_dock = self.catalog() if self.catalog else None
        catalog, record, image = listed[0]
        note = catalog_dock.orient_listed(record, catalog, dock, image.id) if catalog_dock is not None else ""
        dock.show()
        dock.raise_()
        return note

    def record_without_files(self, pairs: list) -> dict:
        """「ファイルなしで記録」: the images in 観測記録's image list (ID, time and footprint from the catalog), QGIS in front."""
        problems: list[str] = []
        note = self._list_without([(c, None, [r]) for c, r in pairs], problems)
        self._problems(problems)
        bring_to_front(self.iface.mainWindow())
        if note is None:
            raise FeedError(" / ".join(problems))
        return {"message": "。".join(x for x in ("観測記録の画像一覧に追加", note) if x)}

    def _shown(self, layers: list, close_previous: bool) -> dict:
        """
        Images opened from the page: the map in their CRS and turned as the catalog dock's 「投影法を画像に合わせる」・「向き」
        say (before those opened before close: the map is put back only when none is left), those before closed
        (「前の画像を閉じる」), QGIS in front at them.
        """
        bring_to_front(self.iface.mainWindow())
        if not layers:
            return {"message": "画像の表示に失敗（理由は MIKAGE のメッセージバーに表示）", "opened": 0}
        dock = self.catalog() if self.catalog else None
        note = dock.orient_map(layers) if dock is not None else ""
        ids = [layer.id() for layer in layers]
        if close_previous:
            close_layers([i for i in self.last_opened if i not in ids])
            self.last_opened = ids
        else:
            self.last_opened = []
        if dock is not None:
            dock.zoom_to_layers(layers)
        return {"message": "。".join(x for x in (f"MIKAGE で表示（{len(layers)} 枚）", note) if x), "opened": len(layers)}

    def see_on_map(self, record) -> dict:
        """「MIKAGE の地図に表示」: QGIS in front, the map at the image's footprint (a margin around it), flashed."""
        bring_to_front(self.iface.mainWindow())
        shape = footprint(record.geometry)
        if shape is None:
            raise FeedError("この画像には範囲なし")
        box = QgsRectangle(shape.boundingBox())
        canvas = self.iface.mapCanvas()
        if not fit_map(canvas, box.buffered(max(box.width(), box.height()) * 0.2 + 0.001)):
            raise FeedError("地図は画像の範囲へ移動不可")
        canvas.refresh()
        QTimer.singleShot(200, lambda: canvas.flashGeometries([shape], QgsCoordinateReferenceSystem("EPSG:4326")))
        return {"message": "MIKAGE の地図に表示"}
