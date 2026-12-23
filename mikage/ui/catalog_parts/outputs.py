"""
画像カタログドックの書き出しと受け渡し (ui/catalog_parts, docs/architecture.md): the chosen images to an event, their paths copied,
their folders, their files to an external program (外部ソフトで開く), the list as a layer. A part of CatalogDock
(ui/catalog_dock.py): its methods as they were, on the dock's widgets and state.
"""
from __future__ import annotations

import os

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QApplication

from ...core import audit, classification
from ...core.catalog.api import PathError
from ...core.external_apps import MOST_AT_ONCE, ExternalApp
from ...qgis_io.catalog_io import Cancelled, RecordFolder, locate_record, record_folder, results_layer
from ...qgis_io.external_apps_io import hand_over
from ..external_apps import said
from .common import TITLE


class OutputsPart:
    """画像カタログドックの書き出しと受け渡し."""

    def event_items(self, records=None) -> list:
        """The chosen images as items of an event."""
        from ...core.events import LinkItem
        from ...core.util import ms_of

        records = records if records is not None else self.chosen()
        return [LinkItem("image", r.id, label=" ".join(x for x in (r.id, r.sensor) if x), time=ms_of(r.acquired),
                         source=self.catalog_of(r).url, level=classification.image_value(r.level))
                for r in records if r.id and self.catalog_of(r) is not None]

    def add_to_event(self):
        """「イベントに追加」: the chosen images into an open event (a menu of them)."""
        if not self.event_items():
            self.status.setText(self.tr("一覧で画像を選択（Ctrl・Shift + クリックで複数）"))
            return None
        events = self.event_linker() if self.event_linker else None
        # Its menu of events under 「その他」 (where 「イベントに追加」 is; also the right-click menu's).
        return events.offer(self.buttons["more"], self.event_items) if events else None

    def copy_paths(self) -> None:
        """Copies where the chosen images are (their URL or path), one per line."""
        paths = [r.source.value for r in self.chosen() if r.source]
        if not paths:
            self.status.setText(self.tr("画像の場所なし"))
            return
        QApplication.clipboard().setText("\n".join(paths))
        audit.record("copy", "image-paths", count=len(paths), ids=[r.id for r in self.chosen() if r.source],
                     detail=classification.detail(classification.of_images(r.level for r in self.chosen() if r.source)))
        self.status.setText(self.tr("パス {n} 件をコピー").format(n=len(paths)))

    def open_folders(self, records=None) -> list[RecordFolder]:
        """
        「フォルダを開く」 (tsudo, 2026-11-19, instead of 「フォルダの対応を消去」): the
        folders of the chosen images (`records`) in Explorer, after the rewrites
        of `pathMappings` when the rewritten place is there (else the path as
        written; catalog_io.record_folder), an image file selected in its
        folder. Each folder once, at most MAX_FOLDERS. The folders shown.
        """
        records = self.chosen() if records is None else list(records)
        if not records:
            self.status.setText(self.tr("一覧で画像を選択（Ctrl・Shift + クリックで複数）"))
            return []
        shown: list[RecordFolder] = []
        ids: list[str] = []
        problems: list[str] = []
        more = False
        for record in records:
            try:
                where = record_folder(record, self.context.config.path_mappings, self.choose_folder)
            except Cancelled:
                break
            except PathError as error:
                problems.append(str(error))
                continue
            if any(os.path.normcase(s.folder) == os.path.normcase(where.folder) for s in shown):
                continue
            if len(shown) == self.MAX_FOLDERS:
                more = True
                break
            if not self.show_folder(where.folder, where.file):
                problems.append(self.tr("フォルダ「{f}」の表示に失敗").format(f=where.folder))
                continue
            shown.append(where)
            ids.append(record.id)
        if shown:
            audit.record("open", "image-folder", count=len(shown), ids=ids, detail={"folders": [s.folder for s in shown]})
        if len(shown) == 1:
            text = self.tr("フォルダを開く: {f}").format(f=shown[0].folder) + (self.tr("（読み替え先）") if shown[0].rewritten else "")
        elif shown:
            text = self.tr("フォルダ {n} 件を開く").format(n=len(shown)) + (self.tr("（先頭の {m} 件）").format(m=self.MAX_FOLDERS) if more else "")
        else:
            text = ""
        if problems:
            text = "　".join(t for t in (text, problems[-1] if len(problems) == 1 else
                                          self.tr("{n} 件は表示に失敗（{p}）").format(n=len(problems), p=problems[-1])) if t)
        if text:
            self.status.setText(text)
        return shown

    def _show_external(self) -> None:
        """外部ソフトで開く: offered with the settings file's `externalApps`, in a list of images with files."""
        if getattr(self, "external", None) is None:  # the catalog chosen while the dock is still being made
            return
        self.external.offer(self.context.config.external_apps, self.has_files())
        self.external.set_enabled(bool(self.table.selectionModel().selectedRows()))
        # 「ENVI と連携」: whatever the catalog chosen (it is for every image MIKAGE opens).
        self.link_boxes.offer(self.context.config.external_apps)

    def open_externally(self, app: ExternalApp, records=None) -> list[str]:
        """
        外部ソフトで開く (tsudo 2026-12-18): the files of the chosen images (`records`) handed to the program `app`, each
        its first argument (core/external_apps.py), found as 「開く」 finds them: the rewrites of `pathMappings` first,
        the folder chosen for a prefix (asked the first time), a folder's images chosen in the same window
        (all of them when there is one). At most MOST_AT_ONCE files; an image at a URL or of a catalog without files
        has none to hand over (why, in the status). The files handed over.
        """
        records = self.chosen() if records is None else list(records)
        if not records:
            self.status.setText(self.tr("一覧で画像を選択（Ctrl・Shift + クリックで複数）"))
            return []
        mappings, names = self.context.config.path_mappings, self.context.known_names()
        files: list[str] = []
        ids: list[str] = []
        problems: list[str] = []
        more = False
        for record in records:
            if len(files) >= MOST_AT_ONCE:
                more = True
                break
            catalog = self.catalog_of(record)
            label = record.id or self.tr("画像")
            if catalog is None or not catalog.image_files:
                problems.append(self.tr("{id} はファイルのない画像。外部ソフトに渡せるファイルなし").format(id=label))
                continue
            try:
                where = locate_record(record, catalog, mappings, self.choose_folder, names)
            except Cancelled:
                break
            except PathError as error:
                problems.append(str(error))
                continue
            if where.is_url:
                problems.append(self.tr("{id} の画像は URL（{url}）。外部ソフトに渡せるファイルなし").format(id=label, url=where.place))
                continue
            paths = [where.place]
            if where.files:
                chosen = list(where.files)
                if len(chosen) > 1 or where.more:
                    chosen = self.choose_images(record, chosen, where.more)
                    if not chosen:
                        break
                paths = [os.path.join(where.place, *rel.split("/")) for rel in chosen]
            for path in paths:
                if len(files) >= MOST_AT_ONCE:
                    more = True
                    break
                files.append(path)
                ids.append(record.id)
        handed, failed = hand_over(app, files, ids) if files else ([], [])
        text = said(app, handed, problems + failed, more)
        if text:
            self.status.setText(text)
        return handed

    def add_layer(self):
        """
        The list as a layer of footprints (every attribute; the temporal controller on 撮像日時). A list of several
        catalogs: a layer for each (their attributes differ), the first returned.
        """
        groups: dict[int, tuple] = {}
        for r in self.model.records:
            catalog = self.catalog_of(r)
            if catalog is not None:
                groups.setdefault(id(catalog), (catalog, []))[1].append(r)
        layers = []
        for catalog, records in groups.values():
            info = self.layers.get(catalog.url)
            name = f"{TITLE} {catalog.label}" if self.reference is None else f"{TITLE} {catalog.label} 類似画像"
            layer = results_layer(records, catalog, info.types if info else {}, name)
            QgsProject.instance().addMapLayer(layer)
            layers.append(layer)
        return layers[0] if layers else None
