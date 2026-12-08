"""
画像カタログドックの結合画像 (core/image_joins.py, ui/catalog_parts): 「結合して開く」（画像ファイルのないカタログでは
「結合して記録」）and 「結合を解く」 on the chosen images, and the joined images of the listed ones read (the list marks
their scenes). A part of CatalogDock (ui/catalog_dock.py).
"""
from __future__ import annotations

from typing import Callable

from qgis.PyQt.QtWidgets import QMessageBox

from ...core.image_joins import moved_into, neighbours, new_join
from ...core.obs.api import RecordQuery, now_ms
from ...core.util import ms_of
from ...qgis_io.image_joins_io import keeper_of
from ..image_join_dialog import ask_join


class JoiningPart:
    """画像カタログドックの結合画像."""

    def _joins_read(self, records) -> None:
        """
        The joined images of the listed images read (the list marks their scenes; opening one opens the whole): those
        joined by hand, then what the 結合ルール in use join among them (counted among the listed ones until opened).
        """
        keeper = keeper_of(self.context)
        records = list(records)
        ids = [(r.id or "").strip() for r in records if (r.id or "").strip()]
        if not ids:
            return

        def failed(message: str) -> None:
            self.status.setText(self.tr("結合画像の読み込みに失敗: {m}").format(m=message))

        def marked(_rules=None) -> None:
            if keeper.mark_listed(records) and keeper.rules:
                keeper.changed.emit()

        def by_rules(_joins=None) -> None:
            if keeper.rule_source is not None:
                keeper.load_rules(marked, failed)

        if not keeper.looked_up(ids):
            keeper.load(ids, by_rules, failed)
        else:
            by_rules()

    def join_rules_changed(self) -> None:
        """The 結合ルール or a team's choice of them changed: what they joined forgotten, the list marked again."""
        keeper_of(self.context).forget_rules()
        if self.model.records:
            self._joins_read(self.model.records)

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
            chosen = neighbours(chosen[0], [r for r in self.model.records if self.catalog_of(r) is catalog], keeper.by_hand)
            if len(chosen) == 1:
                self.status.setText(self.tr("{id} につながるシーンが一覧にない（同じセンサー・2 分以内・範囲が接する）。"
                                            "結合するシーンを Ctrl + クリックで選択").format(id=chosen[0].id))
                return
        files = catalog is None or catalog.image_files
        # (Scenes a 結合ルール joined may be joined by hand: the join by hand wins.)
        scenes = ask_join(chosen, keeper.by_hand, keeper.where(), files, self)
        if not scenes:
            return
        join = new_join(scenes)
        self.status.setText(self.tr("結合画像 {id} を保存中…").format(id=join.id))

        def opened() -> None:
            if catalog is not None:
                self.open_catalog_records(catalog, scenes)

        def saved(_join) -> None:
            self.status.setText(self.tr("{join} を作成").format(join=join.text()))
            self._move_records(join, scenes, opened)

        def failed(message: str) -> None:
            self.status.setText(self.tr("結合画像を保存できない: {m}").format(m=message))

        keeper.save(join, saved, failed)

    def _move_records(self, join, scenes, then: Callable[[], None]) -> None:
        """
        The records the scenes already have (観測記録・不可範囲 of the store chosen in 観測記録, recorded on a scene opened
        alone) moved onto the joined image after asking (core/image_joins.moved_into), then `then()`; at once when
        there are none (or no store).
        """
        dock = self.observations() if self.observations else None
        book = getattr(dock, "book", None) if dock is not None else None
        if book is None:
            then()
            return
        head = next((r for r in scenes if (r.id or "").strip() == join.id), None)
        head_time = ms_of(head.acquired) if head is not None else None
        store, area_store, by = book.store, book.area_store, book.observer()
        self.status.setText(self.tr("シーンの記録を確認中…"))

        def work(_task):
            now = now_ms()
            records = moved_into(join, head_time, store.find(RecordQuery(image_ids=tuple(join.scenes))), now, by)
            areas = moved_into(join, head_time, area_store.find(image_ids=list(join.scenes)), now) if area_store is not None else []
            return records, areas

        def found(result) -> None:
            records, areas = result
            self.status.setText("")
            if not records and not areas:
                then()
                return
            answer = QMessageBox.question(self, self.tr("記録を結合画像へ移す"), self.tr(
                "シーンに、結合する前に付けた記録があります（{store}）。\n\n観測記録 {n} 件・不可範囲 {m} 件\n\n"
                "結合画像 {id} へ移す？ 移すと、画像 ID が {id}、画像のファイルが「シーンの画像 ID/ファイル」になる。"
                "移さないと、2 枚目以降のシーンの記録は結合画像に出ない").format(store=store.label, n=len(records), m=len(areas), id=join.id))
            if answer != QMessageBox.StandardButton.Yes:
                then()
                return
            self.status.setText(self.tr("記録を結合画像へ移しています…"))

            def save(_task):
                if records:
                    store.save(records)
                if areas:
                    area_store.save(areas)
                return len(records), len(areas)

            def moved(counts) -> None:
                self.status.setText(self.tr("観測記録 {n} 件・不可範囲 {m} 件を結合画像 {id} へ移した").format(n=counts[0], m=counts[1], id=join.id))
                reload = getattr(dock, "reload", None)
                if callable(reload):
                    reload()
                then()

            def not_moved(message: str) -> None:
                self.status.setText(self.tr("記録を移せない（結合はそのまま。「結合を解く」で戻せる）: {m}").format(m=message))
                then()

            self._start(self.tr("記録を結合画像へ移す"), save, moved, not_moved)

        def unread(message: str) -> None:
            self.status.setText(self.tr("シーンの記録を確認できない（記録は移していない）: {m}").format(m=message))
            then()

        self._start(self.tr("シーンの記録の確認"), work, found, unread)

    def unjoin_chosen(self) -> None:
        """「結合を解く」: the joined images of the chosen scenes taken apart (for everyone), after asking; their records stay on the first scene."""
        if self.denied("catalog.join"):
            return
        keeper = keeper_of(self.context)
        joins = list({j.id: j for j in (keeper.of((r.id or "").strip()) for r in self.chosen()) if j is not None}.values())
        ruled = [j for j in joins if not j.manual]
        joins = [j for j in joins if j.manual]
        if ruled and not joins:
            self.status.setText(self.tr("{id} は結合ルール「{rule}」でまとめた画像で、解けない（チームの結合ルールを外すか、"
                                        "シーンを選んで「結合して開く」で組み直す）").format(id=ruled[0].id, rule=ruled[0].rule))
            return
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
