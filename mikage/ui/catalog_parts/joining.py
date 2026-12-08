"""
画像カタログドックの結合画像 (core/image_joins.py, ui/catalog_parts): 「結合して開く」（画像ファイルのないカタログでは
「結合して記録」）and 「結合を解く」 on the chosen images, and the joined images of the listed ones read (the list marks
their scenes). A part of CatalogDock (ui/catalog_dock.py).
"""
from __future__ import annotations

from qgis.PyQt.QtWidgets import QMessageBox

from ...core.image_joins import neighbours, new_join
from ...qgis_io.image_joins_io import keeper_of
from ..image_join_dialog import ask_join


class JoiningPart:
    """画像カタログドックの結合画像."""

    def _joins_read(self, records) -> None:
        """The joined images of the listed images read (the list marks their scenes; opening one opens the whole)."""
        keeper = keeper_of(self.context)
        ids = [(r.id or "").strip() for r in records if (r.id or "").strip()]
        if ids and not keeper.fresh(ids):
            keeper.load(ids, failed=lambda m: self.status.setText(self.tr("結合画像の読み込みに失敗: {m}").format(m=m)))

    def _joins_changed(self) -> None:
        self.model.set_joins(keeper_of(self.context).of)

    def join_chosen(self) -> None:
        """
        「結合して開く」: the chosen images (one chosen: it and the scenes of its take found in the list) joined into one
        image after a look (ui/image_join_dialog.py), kept for everyone (or on this PC), then opened (recorded
        without their files in a catalog without image files).
        """
        if self.denied("catalog.join"):
            return
        chosen = self.chosen()
        if not chosen:
            self.status.setText(self.tr("結合するシーンを一覧で選択（Ctrl・Shift + クリックで複数。1 件だけならつながるシーンを探す）"))
            return
        catalogs = {id(self.catalog_of(r)) for r in chosen}
        if len(catalogs) > 1:
            self.status.setText(self.tr("違うカタログの画像は結合できない"))
            return
        catalog = self.catalog_of(chosen[0])
        keeper = keeper_of(self.context)
        if not keeper.fresh([r.id for r in chosen if r.id]):
            # (Whether one is in a joined image already: read first, then asked.)
            self.status.setText(self.tr("結合画像を確認中…"))
            keeper.load([r.id for r in chosen if r.id], done=lambda _j: self._join_asked(chosen, catalog),
                        failed=lambda m: self.status.setText(self.tr("結合画像の読み込みに失敗: {m}").format(m=m)))
            return
        self._join_asked(chosen, catalog)

    def _join_asked(self, chosen, catalog) -> None:
        keeper = keeper_of(self.context)
        self.status.setText("")
        if len(chosen) == 1:
            join = keeper.of((chosen[0].id or "").strip())
            if join is not None:
                self.status.setText(self.tr("{id} はすでに{join}に入っている（開くと結合画像として開く）").format(id=chosen[0].id, join=join.text()))
                return
            chosen = neighbours(chosen[0], [r for r in self.model.records if self.catalog_of(r) is catalog], keeper.of)
            if len(chosen) == 1:
                self.status.setText(self.tr("{id} につながるシーンが一覧にない（同じセンサー・2 分以内・範囲が接する）。"
                                            "結合するシーンを Ctrl + クリックで選択").format(id=chosen[0].id))
                return
        files = catalog is None or catalog.image_files
        scenes = ask_join(chosen, keeper.of, keeper.where(), files, self)
        if not scenes:
            return
        join = new_join(scenes)
        self.status.setText(self.tr("結合画像 {id} を保存中…").format(id=join.id))

        def saved(_join) -> None:
            self.status.setText(self.tr("{join} を作成").format(join=join.text()))
            if catalog is not None:
                self.open_catalog_records(catalog, scenes)

        def failed(message: str) -> None:
            self.status.setText(self.tr("結合画像を保存できない: {m}").format(m=message))

        keeper.save(join, saved, failed)

    def unjoin_chosen(self) -> None:
        """「結合を解く」: the joined images of the chosen scenes taken apart (for everyone), after asking; their records stay on the first scene."""
        if self.denied("catalog.join"):
            return
        keeper = keeper_of(self.context)
        joins = list({j.id: j for j in (keeper.of((r.id or "").strip()) for r in self.chosen()) if j is not None}.values())
        if not joins:
            self.status.setText(self.tr("結合画像のシーンを一覧で選択（画像 ID に「結合」の印があるもの）"))
            return
        names = "\n".join(j.text() for j in joins)
        answer = QMessageBox.question(
            self, self.tr("結合を解く"),
            self.tr("次の結合画像を解く（{where}から消す。ほかの人にも効く）。\n\n{names}\n\n"
                    "付けた観測記録は先頭のシーンの画像 ID のまま残る（ほかのシーンを開いても出ない）").format(where=keeper.where(), names=names))
        if answer != QMessageBox.StandardButton.Yes:
            return
        left = list(joins)

        def done(_n, join) -> None:
            left.remove(join)
            if not left:
                self.status.setText(self.tr("結合を解いた（{n} 件）").format(n=len(joins)))

        for join in joins:
            keeper.delete(join, lambda n, join=join: done(n, join),
                          lambda m, join=join: self.status.setText(self.tr("{id} の結合を解けない: {m}").format(id=join.id, m=m)))
