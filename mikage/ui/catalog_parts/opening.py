"""
画像カタログドックの画像を開く (ui/catalog_parts, docs/architecture.md): opening the images (files, folders, by id, again), and
「ファイルなしで記録」. A part of CatalogDock (ui/catalog_dock.py): its methods as they were, on the dock's widgets and state.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.core import Qgis, QgsProject
from qgis.PyQt.QtWidgets import QFileDialog, QPushButton

from ...core.catalog.api import (
    CatalogConfig, PathError, PathMapping, OpenedImage, CatalogRecord, lookup_order, record_of, records_by_ids, time_text,
)
from ...qgis_io import layer_changes
from ...qgis_io.image_joins_io import head_of, joined_image, keeper_of, missing_scenes, units_of
from ...qgis_io.obs_images import IMAGE_ID
from ...qgis_io.open_ahead import Ask
from ...qgis_io.overviews_io import queue as overview_queue
from ...qgis_io.catalog_io import (
    Cancelled, add_or_choose, close_layers, listed_record, located_again, open_joined, open_located, open_record,
    opened_images, record_of_layer,
)
from ..docks import plain_tip, push_message
from ..image_files_dialog import choose_image_files
from ..opening_ahead import Openings
from .. import open_again_dialog
from .common import TITLE


#: Scenes' records read for joined images kept at most this many (the oldest forgotten first).
MOST_SCENE_RECORDS = 500


class OpeningPart:
    """画像カタログドックの画像を開く."""

    #: Set while what waited for the joined images is done again (_join_units: no second read).
    _joins_ready = False

    # ---- 結合画像 (core/image_joins.py) ----

    def _scene_records(self) -> dict:
        """The records of joined images' scenes read from the catalogs (not among those opened), by scene id."""
        cache = self.__dict__.get("_join_scene_records")
        if cache is None:
            cache = self.__dict__["_join_scene_records"] = {}
        return cache

    def _keep_scene_records(self, found: dict) -> None:
        cache = self._scene_records()
        self.records_now(found.values())
        cache.update(found)
        for key in list(cache)[:max(0, len(cache) - MOST_SCENE_RECORDS)]:
            del cache[key]

    def _join_units(self, records, again: Callable[[], object], unread: Optional[Callable[[], None]] = None) -> Optional[list]:
        """
        The records as they open (結合画像): (joined image, its scenes' records in order) for a scene of one, its other
        scenes read from its catalog, else (None, [record]); in the order given, each joined image once. None while
        the joined images or their scenes are read (a task): `again()` once they are. When they cannot be read nothing
        opens and the status says why (a scene opened alone would put its records apart from the joined image's);
        `unread()` then.
        """
        keeper = keeper_of(self.context)
        records = list(records)
        ids = [(r.id or "").strip() for r in records if (r.id or "").strip()]
        if ids and not keeper.shared and not keeper.fresh(ids):
            keeper.lookup(ids)  # (this PC's file: at once)
        if not ids or self._joins_ready or (keeper.fresh(ids) and not self._missing_scenes(records)):
            return self._units(records)
        groups: dict[int, tuple] = {}
        for r in records:
            catalog = self.catalog_of(r)
            if catalog is not None:
                groups.setdefault(id(catalog), (catalog, []))[1].append(r)
        client = self.context.esri()
        self.status.setText(self.tr("結合画像を確認中…"))

        def work(task):
            found: dict = {}
            for catalog, rs in groups.values():
                found.update(keeper.scenes_for(client, catalog, rs, task.isCanceled))
            return found

        def done(found: dict) -> None:
            self._keep_scene_records(found)
            keeper.changed.emit()
            self.status.setText("")
            self._joins_ready = True
            try:
                again()
            finally:
                self._joins_ready = False

        def failed(message: str) -> None:
            text = self.tr("結合画像の表を読み込めないため、画像を開かずに中止（結合されたシーンを 1 枚ずつ開くと記録が分かれる）: {m}").format(m=message)
            self.status.setText(text)
            self.iface.messageBar().pushWarning(TITLE, plain_tip(text))
            if unread is not None:
                unread()

        self._start(self.tr("結合画像の確認"), work, done, failed)
        return None

    def _known_scenes(self, records) -> dict:
        """Scenes' records at hand for the records' joined images: those read, and the list's (of the same catalogs)."""
        catalogs = {id(self.catalog_of(r)) for r in records}
        known = {(r.id or "").strip(): r for r in self.model.records if (r.id or "").strip() and id(self.catalog_of(r)) in catalogs}
        known.update(self._scene_records())
        return known

    def _missing_scenes(self, records) -> list[str]:
        """The scenes of the records' joined images (as known) whose records are neither given nor at hand."""
        return missing_scenes(keeper_of(self.context), records, self._known_scenes(records))

    def _units(self, records) -> list:
        return units_of(keeper_of(self.context), records, self._known_scenes(records))

    _head_of = staticmethod(head_of)

    # ---- 画像を開く処理を裏で (ui/opening_ahead.py) ----

    def _read_ahead(self, asks: list, again: Callable[[], object], dropped: Optional[Callable[[], None]] = None,
                    keep_previous: bool = False) -> bool:
        """
        True when images can be opened now; False while those over the network are found and opened in a task:
        `again()` once they are (its joined images not asked for again), `dropped()` when they are given up.
        """
        openings = self.__dict__.get("_openings")
        if openings is None:
            openings = self.__dict__["_openings"] = Openings(
                self.context, self.status.setText, lambda record, files, more: self.choose_images(record, files, more))

        def go() -> None:
            before, self._joins_ready = self._joins_ready, True
            try:
                again()
            finally:
                self._joins_ready = before

        return openings.ready(asks, go, alone=self.close_previous.isChecked() and not self._keeping and not keep_previous, dropped=dropped)

    def _asks(self, catalog: CatalogConfig, records) -> list[Ask]:
        """The images opened for a catalog's records (a scene of a joined image: all its scenes)."""
        return [Ask(catalog, r) for _join, rs in self._units(records) for r in rs]

    def choose_images(self, record, files: list[str], more: bool) -> Optional[list[str]]:
        """Which of a record's images (its folder's files matching `imagePatterns`) to open."""
        return choose_image_files(self, record, files, more)

    def choose_folder(self, mapping: PathMapping) -> Optional[str]:
        return QFileDialog.getExistingDirectory(self, self.tr("「{label}」（{prefix}）のフォルダの選択").format(label=mapping.label, prefix=mapping.prefix)) or None

    def _activated(self, record: CatalogRecord) -> None:
        """A double click: the image opened, or recorded without its file when its catalog has no image files."""
        self.open_records([record])

    def record_without_files(self, records=None):
        """
        「ファイルなしで記録」: the chosen images (`records`) listed in 観測記録
        without their files, with the catalog's id, time and footprint; the
        first one is recorded on (the map moved to it). A scene of a joined
        image: the joined image (every scene's footprint). Its entry, None when
        none could be (or while the joined images are read).
        """
        if self.denied("catalog.record"):
            return None
        records = self.chosen() if records is None else self.records_now(records)
        units = self._join_units(records, lambda: self.record_without_files(records))
        if units is None:
            return None
        listed = []
        for join, rs in units:
            if not rs:
                continue
            image = listed_record(rs[0]) if join is None else joined_image(join, rs)
            if image is not None:
                listed.append((rs[0] if join is None else self._head_of(join, rs), image))
        images = [i for _r, i in listed]
        if not images:
            self.status.setText(self.tr("画像 ID のある画像を一覧で選択（Ctrl・Shift + クリックで複数）"))
            return None
        dock = self.observations() if self.observations else None
        # (Their footprints' layers added and those before removed: 観測記録 follows once, at the end.)
        with layer_changes.together():
            return self._list_records(images, listed, dock)

    def _list_records(self, images: list, listed: list, dock):
        """record_without_files once the images are known."""
        # 「前の画像を閉じる」 (tsudo 2026-11-25: ファイルなしの画像も): those listed here before go off the list once these are on it.
        closing = self.close_previous.isChecked() and not self._keeping
        together = self._together if closing else None
        # The map not put back as those before go (their footprints' layers): it is turned for these next.
        with self.orienter.holding():
            entry = dock.list_catalog_images(images, self.last_listed if closing and together is None else []) if dock is not None else None
            note = self._orient_listed(listed[0][0], dock, images[0].id) if entry is not None else ""
        if entry is None:
            self.status.setText(self.tr("観測記録は使用不可（記録の保存先が未設定）"))
            return None
        if together is not None:
            # Opened with other catalogs' images (open_records_of): what was before goes once all are open.
            together[1].extend(i.id.strip() for i in images)
        elif self._keeping:
            pass  # (beside those before: neither closing them nor closed by the next)
        elif closing:
            # The images opened here before with their files close too: the one looked at now is this one
            # (one of the same id stays: 観測記録 records on it).
            listed_ids = [i.id.strip() for i in images]
            project = QgsProject.instance()
            close_layers([i for i in self.last_opened
                          if project.mapLayer(i) is None or str(project.mapLayer(i).customProperty(IMAGE_ID) or "") not in listed_ids])
            self.last_opened = []
            self.last_listed = listed_ids
        else:
            self.last_listed = []
        if len(images) == 1:
            text = self.tr("{id} を観測記録へ追加（ファイルなし）").format(id=entry.name)
        else:
            text = self.tr("{n} 件を観測記録へ追加（ファイルなし）。◀ ▶ で次の画像").format(n=len(images))
        self.status.setText(text + ("\n" + note if note else ""))
        #: What 「向き」 did at the last opening (kept for the status lines set after).
        self.orient_note = note
        return entry

    def _orient_listed(self, record: CatalogRecord, dock, image_id: str) -> str:
        """「向き」 for an image recorded here without its file (orient_listed); what was done ("" for nothing)."""
        if self._together is not None and self._together_turned:
            return ""
        match = self.match_crs.isChecked() and not self.match_crs.isHidden()
        orientation = (self.orientation_box.currentData() or "north") if not self.orientation_row.isHidden() else "north"
        note = self.orient_listed(record, self.catalog_of(record), dock, image_id, match, orientation)
        if self._together is not None and dock is not None and dock.listed_layer(image_id) is not None:
            self._together_turned = True
        return note

    def orient_listed(self, record: CatalogRecord, catalog: Optional[CatalogConfig], dock, image_id: str, match: bool = False,
                      orientation: Optional[str] = None) -> str:
        """
        「向き」 for an image recorded without its file (tsudo 2026-12-03: 画像なしのカタログのときも、地図の回転だけは): the
        map turned for its footprint's layer by its catalog's 方位角 (`match`: 「投影法を画像に合わせる」 too, when it is
        shown: a list with images that have files), fitted to it as turned; put back when that layer goes. What was
        done ("" for nothing). `orientation` None: the dock's 「向き」 (新着画像 of the page, ui/feed_web.py).
        """
        layer = dock.listed_layer(image_id) if dock is not None else None
        if layer is None:
            return ""
        canvas = self.canvas
        before = (canvas.mapSettings().destinationCrs().authid(), canvas.rotation())
        note = self.orienter.orient([layer], match, orientation or self.orientation_box.currentData() or "north",
                                    found_of=lambda _layer: (record, catalog) if catalog is not None else None)
        if (canvas.mapSettings().destinationCrs().authid(), canvas.rotation()) != before:
            # (listed: the map went to its box before it was turned)
            self.zoom_to_layers([layer])
        return note

    def open_records(self, records) -> list:
        """
        Opens images of the list as raster layers (a record whose path is a
        folder: the images chosen among its files, in a group); the reason is
        shown for those that cannot be opened, with 「ファイルなしで記録」 for
        them. With 「前の画像を閉じる」, the images opened here before close
        once these are open (not when none could be), and those recorded here
        without their files go off 観測記録's list; with 「開いた画像へ移動」
        the map goes to those opened. In a catalog without image files, they
        are recorded without their files instead (「前の画像を閉じる」 too).
        """
        groups: dict[int, tuple] = {}
        for r in records:
            catalog = self.catalog_of(r)
            if catalog is not None:
                groups.setdefault(id(catalog), (catalog, []))[1].append(r)
        # A list of several catalogs (core/catalog/cross.py): each image as its own catalog says, together.
        return self.open_records_of(list(groups.values()))

    def open_records_of(self, groups: list) -> list:
        """
        open_catalog_records for the records of several catalogs at once ((catalog, records) each: ミカゲと話す's
        「全部開いて」 of images found in two catalogs, its 画像 ID of several): opened together, as several chosen in the
        list are, 「前の画像を閉じる」 closing those opened before once all are, none of those opened with them.
        """
        groups = [(self.catalog_now(c), self.records_now(rs)) for c, rs in groups if rs]
        if len(groups) <= 1:
            return self.open_catalog_records(*groups[0]) if groups else []
        # (Their joined images read first for all: opened together after.)
        if self._join_units([r for _c, rs in groups for r in rs], lambda: self.open_records_of(groups)) is None:
            return []
        if not self._read_ahead([a for c, rs in groups for a in self._asks(c, rs)], lambda: self.open_records_of(groups)):
            return []
        with layer_changes.together():
            return self._open_together(groups)

    def _open_together(self, groups: list) -> list:
        self._together = ([], [])
        self._together_turned = False
        layers: list = []
        try:
            for catalog, records in groups:
                layers += self.open_catalog_records(catalog, records)
        finally:
            opened, listed = self._together
            self._together = None
            self._together_turned = False
        if self.close_previous.isChecked() and (opened or listed):
            project = QgsProject.instance()
            close_layers([i for i in self.last_opened if i not in opened and (
                project.mapLayer(i) is None or str(project.mapLayer(i).customProperty(IMAGE_ID) or "") not in listed)])
            unlist = [i for i in self.last_listed if i not in listed]
            self.last_opened, self.last_listed = list(opened), list(listed)
            dock = self.observations() if self.observations else None
            if unlist and dock is not None:
                dock.unlist_catalog_images(unlist)
        return layers

    def open_catalog_records(self, catalog: CatalogConfig, records) -> list:
        """
        open_records for the records of any catalog (not only the one listed): an image looked up by its id. A scene
        of a joined image opens the joined image (all its scenes, in a group named as the first: one image in 観測記録);
        [] while the joined images, and those over the network, are read first (in a task: opened after). Images found
        before the settings file was read again open as it says now (records_now).
        """
        catalog, records = self.catalog_now(catalog), self.records_now(records)
        units = self._join_units(records, lambda: self.open_catalog_records(catalog, records))
        if units is None:
            return []
        if not catalog.image_files:
            self.record_without_files(records)
            return []
        if not self._read_ahead([Ask(catalog, r) for _join, rs in units for r in rs], lambda: self.open_catalog_records(catalog, records)):
            return []
        layers = []
        problems = []
        unopened = []
        already = []
        mappings, names = self.context.config.path_mappings, self.context.known_names()
        # The new images' layers added and those before removed: 観測記録 follows once, at the end (qgis_io/layer_changes.py).
        with layer_changes.together():
            for join, rs in units:
                if not rs:
                    continue
                record = rs[0] if join is None else self._head_of(join, rs)
                try:
                    if join is None:
                        opened = open_record(record, catalog, mappings, self.choose_folder,
                                             lambda r, files, more: self.choose_images(r, files, more), problems, names=names)
                    else:
                        opened = open_joined(join, rs, catalog, mappings, self.choose_folder,
                                             lambda r, files, more: self.choose_images(r, files, more), problems, names=names)
                except Cancelled:
                    break
                except PathError as error:
                    problems.append(str(error))
                    unopened.extend(rs)
                    continue
                # Open already: chosen (and gone to) rather than added twice.
                opened, there = add_or_choose(opened, record)
                if there and not opened:
                    already.append(record.id)
                overview_queue.request(opened, self.context.config.overviews, self.iface.messageBar())
                layers += opened + there
            note = self._opened(layers)
        if already:
            self.status.setText(self.tr("{id} は開いている画像。そのレイヤーを選択").format(id="、".join(already)) +
                                ("\n" + note if note else ""))
        if problems:
            self._say_unopened(problems, [r for r in unopened if r.id])
            self.status.setText(problems[-1])
        return layers

    def open_then(self, catalog: CatalogConfig, records, then: Callable[[list], None], missing: Callable[[], None],
                  keep_previous: bool = False) -> None:
        """
        open_catalog_records, then `then(layers)`, or `missing()` when none could be opened (or the images were given
        up): at once, or once the joined images and those over the network are read. `keep_previous`: see open_from_catalogs.
        """
        catalog, records = self.catalog_now(catalog), self.records_now(records)

        def show() -> None:
            self._keeping = keep_previous
            try:
                layers = self.open_catalog_records(catalog, records)
            finally:
                self._keeping = False
            if layers:
                then(layers)
            else:
                missing()

        def read() -> None:
            if self._read_ahead(self._asks(catalog, records), show, missing, keep_previous):
                show()

        if self._join_units(records, read, missing) is not None:
            read()

    def _opened(self, layers: list) -> str:
        """
        After images opened: 「投影法を画像に合わせる」・「向き」 (before the
        previous ones close: the map is put back only when none is left),
        「前の画像を閉じる」, 「開いた画像へ移動」, and the ids offered by
        「画像 ID で開く」. What 「向き」 did ("" for nothing), for the status.
        """
        note = ""
        if layers:
            # Several catalogs' images opened together (open_records_of): the first turns the map, as the first of a catalog's.
            if self._together is None or not self._together_turned:
                note = self.orient_map(layers)
                self._together_turned = self._together is not None
            # Only those opened with it on close (an image opened before it was turned on stays).
            opened_ids = [layer.id() for layer in layers]
            if self._keeping:
                pass  # (beside those before: neither closing them nor closed by the next)
            elif self.close_previous.isChecked() and self._together is not None:
                # Opened with other catalogs' images (open_records_of): what was before goes once all are open.
                self._together[0].extend(opened_ids)
            elif self.close_previous.isChecked():
                close_layers([i for i in self.last_opened if i not in opened_ids])
                self.last_opened = opened_ids
                self._unlist_previous()
            else:
                self.last_opened = []
                self.last_listed = []
            if self.zoom_opened.isChecked():
                self.zoom_to_layers(layers)
        self._refresh_opened()
        #: What 「向き」 did at the last opening (kept for the status lines set after).
        self.orient_note = note
        return note

    def orient_map(self, layers: list) -> str:
        """「投影法を画像に合わせる」・「向き」 for the images opened (the first of them); what was done."""
        catalogs = self.catalogs()
        typed = self.typed_toward
        return self.orienter.orient(
            layers, self.match_crs.isChecked(), self.orientation_box.currentData() or "north",
            found_of=lambda layer: record_of_layer(layer, catalogs),
            typed_of=(lambda layer: typed(layer)) if typed is not None else (lambda layer: None))

    def set_map_view(self, orientation: Optional[str] = None, match: Optional[bool] = None) -> None:
        """「向き」・「投影法を画像に合わせる」 chosen on the page's 新着画像 (ui/feed_web.py), as if here (None: as it is)."""
        if orientation is not None:
            self.orientation_box.setCurrentIndex(max(0, self.orientation_box.findData(orientation)))
        if match is not None:
            self.match_crs.setChecked(match)

    def _orienter_said(self, text: str) -> None:
        if text:
            self.status.setText(text)

    def _unlist_previous(self) -> None:
        """「前の画像を閉じる」 as images open: those recorded here without their files before go off 観測記録's list (their records stay)."""
        ids, self.last_listed = self.last_listed, []
        dock = self.observations() if self.observations else None
        if ids and dock is not None:
            dock.unlist_catalog_images(ids)

    def _refresh_opened(self) -> None:
        """The ids 「画像 ID で開く」 offers: the images opened on this computer."""
        try:
            ids = list(dict.fromkeys(e.image_id for e in opened_images().items()))
        except Exception:  # noqa: BLE001 (the list unreadable: nothing offered)
            ids = []
        self._opened_model.setStringList(ids)

    def _catalog_of_url(self, url: str) -> Optional[CatalogConfig]:
        return next((c for c in self.catalogs() if c.url == url), None)

    def _fill_recent(self) -> None:
        """「最近開いた画像」: the last images opened here (of the catalogs of the settings file)."""
        self.recent_menu.clear()
        entries = [e for e in opened_images().recent(30) if self._catalog_of_url(e.catalog_url) is not None][:20]
        if not entries:
            action = self.recent_menu.addAction(self.tr("履歴なし（画像を開くとここに表示）"))
            action.setEnabled(False)
            return
        for e in entries:
            # The image's 撮像日時 to the second, as the list shows it.
            when = time_text(e.acquired)
            files = f"（{len(e.opened)} ファイル）" if len(e.opened) > 1 else ""
            action = self.recent_menu.addAction(" ".join(x for x in (e.image_id, when, e.sensor) if x) + files)
            action.setToolTip(plain_tip(e.place))
            action.triggered.connect(lambda _on=False, e=e: self.open_again(e))

    def open_image_id(self, text: str, then: Optional[Callable[[list], None]] = None,
                      missing: Optional[Callable[[], None]] = None) -> None:
        """
        「画像 ID で開く」: an image opened before opens with the files of last
        time (after a look, open_again); else the catalogs are asked for the id
        (in a task) and it opens as from the list. `then` gets the layers
        opened ([] for an image recorded without its file); `missing` is called
        when no catalog has it.
        """
        words = [w for w in (text or "").replace("、", " ").replace(",", " ").split() if w]
        if not words:
            return
        image_id = words[0]
        if len(words) > 1:
            self.status.setText(self.tr("画像 ID は 1 つずつ（{id} を表示）").format(id=image_id))
        entry = next((e for e in opened_images().items() if e.image_id == image_id and self._catalog_of_url(e.catalog_url)), None)
        if entry is not None:
            self.open_again(entry, then, missing)
            return
        self.open_from_catalogs(image_id, then, missing)

    def open_again(self, entry: OpenedImage, then: Optional[Callable[[list], None]] = None,
                   missing: Optional[Callable[[], None]] = None) -> None:
        """
        An image of 開いた画像の履歴 opened with the files of last time, after asking (or looked up again in the
        catalog). A scene of a joined image: the joined image, looked up in the catalog.
        """
        keeper = keeper_of(self.context)
        if not self._joins_ready and not keeper.fresh([entry.image_id]):
            if keeper.shared or keeper.rule_source is not None:
                # (結合ルール: its catalog record read, and its take under the rules in use.)
                catalogs = [c for c in lookup_order(self.catalogs(), self.entry()) if c.fields.get("id")]
                client, image_id = self.context.esri(), entry.image_id

                def work(task):
                    keeper.lookup([image_id], task.isCanceled)
                    if keeper.rule_source is not None:
                        for c in catalogs:
                            found = records_by_ids(client, c, [image_id], None)
                            if found:
                                return keeper.scenes_for(client, c, found, task.isCanceled)
                    return {}

                def read(scenes: dict) -> None:
                    self._keep_scene_records(scenes)
                    self.status.setText("")
                    self._joins_ready = True
                    try:
                        self.open_again(entry, then, missing)
                    finally:
                        self._joins_ready = False

                def failed(message: str) -> None:
                    self.status.setText(self.tr("結合画像の表を読み込めないため、画像を開かずに中止: {m}").format(m=message))

                self.status.setText(self.tr("結合画像を確認中…"))
                self._start(self.tr("結合画像の確認"), work, read, failed)
                return
            keeper.lookup([entry.image_id])
        if keeper.of(entry.image_id) is not None:
            self.open_from_catalogs(entry.image_id, then, missing)
            return
        catalog = self._catalog_of_url(entry.catalog_url)
        if catalog is None:
            self.open_from_catalogs(entry.image_id, then, missing)
            return
        answer = open_again_dialog.ask_open_again(self, entry)
        if answer is None:
            return
        if answer == open_again_dialog.FROM_CATALOG:
            self.open_from_catalogs(entry.image_id, then, missing)
            return
        files = list(answer)
        if entry.missing(files if entry.files else None):
            self.status.setText(self.tr("{id} の前回のファイルが見つからないため、画像カタログで検索").format(id=entry.image_id))
            self.open_from_catalogs(entry.image_id, then, missing)
            return
        record = record_of(entry.feature, catalog)
        if not record.id:
            record.id = entry.image_id
        where = located_again(entry)

        def show() -> None:
            self._open_as_before(entry, record, catalog, where, files, then)

        if self._read_ahead([Ask(catalog, record, where, files or None)], show, missing):
            show()

    def _open_as_before(self, entry: OpenedImage, record: CatalogRecord, catalog: CatalogConfig, where, files: list[str],
                        then: Optional[Callable[[list], None]]) -> None:
        """The end of open_again: the image's files of last time opened."""
        problems: list[str] = []
        try:
            layers = open_located(record, catalog, where, files or None, problems)
        except PathError as error:
            self.status.setText(str(error))
            self.iface.messageBar().pushWarning(TITLE, plain_tip(str(error)))
            return
        with layer_changes.together():
            layers, there = add_or_choose(layers, record)
            overview_queue.request(layers, self.context.config.overviews, self.iface.messageBar())
            layers += there
            note = self._opened(layers)
        if there and len(there) == len(layers):
            text = self.tr("{id} は開いている画像。そのレイヤーを選択").format(id=entry.image_id)
        else:
            text = problems[-1] if problems else self.tr("{id} を前回のファイルで表示（{n} ファイル）").format(id=entry.image_id, n=len(layers))
        self.status.setText(text + ("\n" + note if note and not problems else ""))
        if then is not None:
            then(layers)

    def open_image_ids(self, ids: list[str]) -> None:
        """
        Images opened by several ids at once (ミカゲと話す's 「全部開いて」 of an answer's 画像ID): looked up in the
        catalogs (the one chosen first; in a task) and opened together as from the list (open_records_of: 「前の画像を
        閉じる」 does not close one with the next); one id: open_image_id (開いた画像の履歴 asked about too).
        """
        ids = list(dict.fromkeys(i.strip() for i in ids if i and i.strip()))
        if len(ids) <= 1:
            if ids:
                self.open_image_id(ids[0])
            return
        # The entry chosen first, a group's versions with image files before those without (core/catalog/cross.py).
        catalogs = [c for c in lookup_order(self.catalogs(), self.entry()) if c.fields.get("id")]
        if not catalogs:
            self.status.setText(self.tr("画像 ID で検索可能な画像カタログなし（管理者に連絡: fields.id）［E703］"))
            return
        client = self.context.esri()
        asks = [(c, None) for c in catalogs]
        keeper = keeper_of(self.context)
        self.status.setText(self.tr("画像カタログで {n} 件の画像 ID を検索中…").format(n=len(ids)))

        def work(task):
            left, groups, scenes = list(ids), [], {}
            for c, token in asks:
                if not left:
                    break
                found = records_by_ids(client, c, left, token)
                if found:
                    groups.append((c, found))
                    # (Their joined images and those's other scenes: opened at once after.)
                    scenes.update(keeper.scenes_for(client, c, found, task.isCanceled))
                    got = {r.id for r in found}
                    left = [i for i in left if i not in got]
            return groups, left, scenes

        def done(result) -> None:
            groups, left, scenes = result
            self._keep_scene_records(scenes)
            if not groups:
                self.status.setText(self.tr("画像カタログに該当する画像なし（{n} 件の画像 ID）").format(n=len(ids)))
                return
            self.status.setText("")
            if self._read_ahead([a for c, rs in groups for a in self._asks(c, rs)], lambda: show(groups, left)):
                show(groups, left)

        def show(groups: list, left: list[str]) -> None:
            layers = self.open_records_of(groups)
            text = self.status.text() or (self.tr("画像 ID で {n} 件を表示").format(n=len(ids) - len(left)) if layers else "")
            if left:
                more = "、".join(left[:5]) + ("…" if len(left) > 5 else "")
                text = "\n".join(x for x in (text, self.tr("画像 ID「{ids}」は画像カタログになし").format(ids=more)) if x)
            self.status.setText(text)

        def failed(message: str) -> None:
            self.status.setText(self.tr("画像カタログの検索に失敗: {m}").format(m=message))

        self._start(self.tr("画像 ID の検索"), work, done, failed)

    def open_from_catalogs(self, image_id: str, then: Optional[Callable[[list], None]] = None,
                           missing: Optional[Callable[[], None]] = None, keep_previous: bool = False) -> None:
        """
        The catalogs (the one chosen first) asked for an image id in a task, the image opened as from the list.
        `keep_previous`: opened beside the images opened before whatever 「前の画像を閉じる」 says, and not closed by the
        next (判読の練習: the two images of 変化, tsudo 2026-12-02 「前の画像を閉じる」 on as it starts).
        """
        # The entry chosen first, a group's versions with image files before those without (core/catalog/cross.py).
        catalogs = [c for c in lookup_order(self.catalogs(), self.entry()) if c.fields.get("id")]
        if not catalogs:
            self.status.setText(self.tr("画像 ID で検索可能な画像カタログなし（管理者に連絡: fields.id）［E703］"))
            if missing is not None:
                missing()
            return
        client = self.context.esri()
        asks = [(c, None) for c in catalogs]
        keeper = keeper_of(self.context)
        self.status.setText(self.tr("画像カタログで {id} を検索中…").format(id=image_id))

        def work(task):
            for c, token in asks:
                found = records_by_ids(client, c, [image_id], token)
                if found:
                    # (Its joined image and that's other scenes: opened at once after.)
                    return c, found[0], keeper.scenes_for(client, c, found[:1], task.isCanceled)
            return None

        def done(result) -> None:
            if result is None:
                self.status.setText(self.tr("画像カタログに画像 ID「{id}」の画像なし").format(id=image_id))
                if missing is not None:
                    missing()
                return
            catalog, record, scenes = result
            self._keep_scene_records(scenes)
            if not catalog.image_files:
                self._keeping = keep_previous
                try:
                    entry = self.record_without_files([record])
                finally:
                    self._keeping = False
                if entry is None:
                    gone()
                elif then is not None:
                    then([])
                return
            self.open_then(catalog, [record], shown, gone, keep_previous)

        def shown(layers: list) -> None:
            note = getattr(self, "orient_note", "")
            self.status.setText(self.tr("{id} を表示（{n} ファイル）").format(id=image_id, n=len(layers)) + ("\n" + note if note else ""))
            if then is not None:
                then(layers)

        def gone() -> None:
            if missing is not None:
                missing()  # (its files not found, or their choice cancelled: why is in the status)

        def failed(message: str) -> None:
            self.status.setText(self.tr("画像カタログの検索に失敗: {m}").format(m=message))
            if missing is not None:
                missing()

        self._start(self.tr("画像 ID の検索"), work, done, failed)

    def show_image_ids(self, ids: list[str], title: str = "") -> None:
        """「画像カタログで表示」: the images of these ids listed (from the first catalog that has any of them; in a task)."""
        ids = [i for i in dict.fromkeys(ids) if i]
        # The entry chosen first, a group's versions with image files before those without (core/catalog/cross.py).
        catalogs = [c for c in lookup_order(self.catalogs(), self.entry()) if c.fields.get("id")]
        if not ids or not catalogs:
            self.status.setText(self.tr("画像 ID で検索可能な画像カタログなし（管理者に連絡: fields.id）［E703］") if ids else "")
            return
        client = self.context.esri()
        asks = [(c, None) for c in catalogs]

        def work(_task):
            best = None
            for c, token in asks:
                found = records_by_ids(client, c, ids, token)
                if found and (best is None or len(found) > len(best[1])):
                    best = (c, found)
                if best is not None and len(best[1]) == len(ids):
                    break
            return best

        def done(result) -> None:
            if result is None:
                self.status.setText(self.tr("画像カタログに該当する画像なし（{n} 件の画像 ID）").format(n=len(ids)))
                return
            catalog, records = result
            self.show_records(catalog, records)
            rest = len(ids) - len(records)
            self.status.setText((title or self.tr("指定した画像")) + self.tr(" {n} 件").format(n=len(records)) +
                                (self.tr("（{m} 件はカタログになし）").format(m=rest) if rest else ""))
            self.show()
            self.raise_()

        self._start(self.tr("画像 ID の検索"), work, done)

    def _say_unopened(self, problems: list[str], unopened: list[CatalogRecord]) -> None:
        """Why images could not be opened, in the message bar; with 「ファイルなしで記録」 for those (their raw data elsewhere, say)."""
        bar = self.iface.messageBar()
        dock = self.observations() if self.observations else None
        # The ids and paths are the catalog's (others' text): shown as written, never as HTML.
        text = plain_tip(" / ".join(problems))
        if not unopened or dock is None:
            bar.pushWarning(TITLE, text)
            return
        widget = bar.createMessage(TITLE, text)
        button = QPushButton(self.tr("ファイルなしで記録"))
        button.setToolTip(self.tr("開けなかった画像 {n} 件を、ファイルなしで観測記録の画像一覧へ追加（ID・撮像日時・範囲はカタログから取得）").format(n=len(unopened)))

        def record() -> None:
            self.record_without_files(unopened)
            try:
                bar.popWidget(widget)
            except RuntimeError:  # closed meanwhile
                pass

        button.clicked.connect(record)
        widget.layout().addWidget(button)
        # One at a time (opening again does not stack them).
        before = getattr(self, "unopened_message", None)
        if before is not None and any(w is before for w in bar.items()):
            bar.popWidget(before)
        push_message(bar, widget, Qgis.MessageLevel.Warning, 0)
        #: The last such message (for scripts and tests).
        self.unopened_message = widget
