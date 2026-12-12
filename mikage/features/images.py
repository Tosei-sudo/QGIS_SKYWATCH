"""
画像: 画像カタログ, 新着画像 (the screen of the 統合データ分析 page in the browser, ui/feed_web.py), 通知,
関心地域・地点 and 「類似画像の検索…」 of the layers opened from the catalog.
"""
from __future__ import annotations

from qgis.core import QgsMapLayerType, QgsProject
from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPainter

try:  # Qt6
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QAction

from ..qgis_io.catalog_io import FEATURE
from ..qgis_io.interests_io import InterestBook
from ..qgis_io.map_view_io import typed_toward
from ..qgis_io.org_areas_io import OrgAreaBook
from ..qgis_io.area_lists_io import AreaListBook
from ..ui import area_list_dialog
from ..ui import command_runs as runs
from ..ui.catalog_dock import CatalogDock
from ..ui.docks import plain_tip
from ..ui.feed_web import FeedWeb
from ..ui.interests_dock import InterestsDock
from ..ui.notices_dock import NoticesDock
from .base import DockSpec, Feature, close, disconnect, icon, tr


def badged(base: QIcon, n: int) -> QIcon:
    """The icon with the number of unread notices in a red circle (the icon as it is for none)."""
    if n <= 0:
        return base
    pixmap = base.pixmap(64, 64)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#ffffff"))
    painter.setBrush(QColor("#dc2626"))
    painter.drawEllipse(QRectF(26, 0, 38, 38))
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(26 if n < 10 else 20)
    painter.setFont(font)
    painter.drawText(QRectF(26, 0, 38, 38), int(Qt.AlignmentFlag.AlignCenter), str(n) if n < 100 else "99+")
    painter.end()
    return QIcon(pixmap)


class Images(Feature):
    COMMANDS = ("open_feed",)

    def __init__(self, host):
        super().__init__(host)
        #: What the plugin shows of this feature: the 通知 dock's menu entry (its text carries the unread count),
        #: 新着画像 in the browser (ui/feed_web.FeedWeb), the person's 関心地域・地点 and 「類似画像の検索…」.
        host.notices_action = None
        host.feed_web = None
        host.interests = None
        #: 共有の関心地域 (qgis_io/org_areas_io.OrgAreaBook): the 「共有」 tab of 関心地域・地点 and the cards.
        host.org_areas = None
        #: 管理番号リスト (qgis_io/area_lists_io.AreaListBook): the window 「管理番号リスト」 and the catalog's 範囲.
        host.area_lists = None
        host.similar_action = None
        #: 「結合ルール…」 (ui/image_join_rules_dialog.py), once opened.
        host.join_rules_dialog = None
        # Its ports: 画像カタログ (to open and list images) and 通知 (the imaging plan's reminders).
        host.ports.catalog = lambda: host.docks.get("SatObsImageCatalog")
        host.ports.notices = lambda: host.docks.get("SatObsNotices")
        # 共有の関心地域: the rows of the named area layer (撮像依頼 makes requests of them).
        host.ports.org_areas = lambda: host.org_areas
        # 新着画像's addresses on the 統合データ分析 page (core/feed.py), served by features/analysis.py's server.
        host.ports.feed = lambda: host.feed_web.feed if host.feed_web is not None else None

    def start(self) -> None:
        # 個人の関心地域・地点: the person's own items, for their dock and the 新着画像 cards (qgis_io/interests_io.py).
        self.host.interests = InterestBook(self.context, self.window())
        # 共有の関心地域: the named area layer's areas of interest, for the same dock's 「共有」 and the cards (qgis_io/org_areas_io.py).
        self.host.org_areas = OrgAreaBook(self.context, self.window())
        # 管理番号リスト: lists of named areas made beforehand, searched over in the catalog (qgis_io/area_lists_io.py).
        self.host.area_lists = AreaListBook(self.context, self.window())

    def dock_specs(self) -> dict:
        iface, context, settings, window = self.iface, self.context, self.host.open_settings, self.window()
        return {
            "SatObsImageCatalog": DockSpec("画像カタログ", "catalog", lambda: CatalogDock(iface, context, settings, window)),
            "SatObsNotices": DockSpec("通知", "notices", lambda: NoticesDock(iface, context, settings, window)),
            "SatObsInterests": DockSpec("関心地域・地点", "interests",
                                        lambda: InterestsDock(iface, context, settings, self.host.interests, window,
                                                              org_book=self.host.org_areas)),
        }

    def connect(self) -> None:
        """The image catalog with the notices, the imaging plan's reminders and the layers' right-click menu."""
        host, docks = self.host, self.docks
        catalog, notices = docks["SatObsImageCatalog"], docks["SatObsNotices"]
        # 「イベントに追加」 of the images goes to 「イベント」; 「ファイルなしで記録」 to 「観測記録」.
        catalog.event_linker = self.ports.events
        catalog.observations = self.observations_if_allowed()
        # 「向き」: the satellite's direction typed in クイック幾何補正 (its corrections as read; the enhance feature's keeper).
        catalog.typed_toward = lambda layer: typed_toward(layer, getattr(host, "geo_fix_keeper", None))
        # 範囲「管理番号リスト」 and its 「リストの管理…」.
        catalog.set_area_list_book(host.area_lists, self.open_area_lists)
        # 新着画像 (tsudo, 2026-12-12: 「監視のおっきい画面をブラウザに逃したい」): the screen of the 統合データ分析 page;
        # MIKAGE searches, opens (the catalog's folder dialog) and lists the images without files in 観測記録.
        host.feed_web = FeedWeb(self.iface, self.context, host.interests, host.org_areas, area_lists=host.area_lists)
        host.feed_web.observations = self.observations_if_allowed()
        host.feed_web.saved_areas_changed = catalog.reload_saved_areas
        host.feed_web.choose_folder = catalog.choose_folder
        host.feed_web.choose_images = catalog.choose_images
        host.notices_action = notices.toggleViewAction()

        bell = host.notices_action.icon()

        def unread(n: int) -> None:
            host.notices_action.setText(tr("通知") + (f"（{n}）" if n else ""))
            host.notices_action.setIcon(badged(bell, n))

        notices.unread_changed = unread
        # 通知 ▸ 建物 (建物台帳 段階 3): a building whose state changed opened in 「建物」 (its port); 通知 ▸ 通報's rows of
        # a building's state change too (tsudo 2026-11-30 「通報の方にも入れようやっぱり」).
        notices.buildings.open_building = self._open_building
        notices.alerts.open_change = self._open_change
        # 通知 ▸ 依頼 (撮像依頼の承認制): the 「撮像依頼」 dock's ledger, its form for 「依頼を開く」 and its 「依頼の承認…」.
        notices.requests.requests_dock = self.ports.requests
        # 共有の関心地域's 「撮像依頼…」 and each area's requests: those of 撮像依頼 (read again there: counted again).
        interests = docks.get("SatObsInterests")
        if interests is not None and interests.org is not None:
            interests.org.requests = self.ports.requests
            # 組織台帳: the area's 「組織」.
            interests.org.organizations = self.ports.organizations
            # 「管理番号リストに追加…」: the areas chosen added to a list (the window opened on it).
            interests.org.add_to_area_list = self.add_to_area_list
            host.signals.requests_read.connect(interests.org.requests_read)
        # 通知 ▸ 通報: reports polled from the log table are highlighted in 観測記録 and open there.
        observations = self.ports.observations()
        if observations is not None:  # (not there in a test's small assembly without 観測記録, tests/feature_harness.py)
            self._alerts_to_observations(notices.alerts, observations)
            # 建物台帳's state changes in 「通報」: 通知 ▸ 建物's 「通報に追加」, the lines' buildings opened in 「建物」, and the 用途 names.
            notices.buildings.to_alerts = lambda rows: observations.open_alerts(0).add_changes(rows)
            observations.open_building_change = self._open_change
            observations.building_categories = self._category_names
            # 分担 written in 観測記録: the catalog's 分担 column of that image read again.
            observations.assignment_bar.written.connect(catalog.work_changed)
            # 画像の評価 saved there: its 評価 column read again.
            observations.review_bar.written.connect(catalog.rating_changed)
        # 「類似画像の検索…」 in the right-click menu of layers opened from the catalog.
        host.similar_action = QAction(icon("catalog"), tr("類似画像の検索…"), self.window())
        host.similar_action.triggered.connect(lambda: catalog.find_similar_of_layer(self.iface.activeLayer()))
        self.iface.addCustomActionForLayerType(host.similar_action, "", QgsMapLayerType.RasterLayer, False)
        QgsProject.instance().layersAdded.connect(self._layers_added)
        self._layers_added(QgsProject.instance().mapLayers().values())

    def _open_building(self, building_id: str) -> None:
        buildings = self.ports.buildings()
        if buildings is not None:
            buildings.show_building(building_id)

    def _open_change(self, change_id: str, building_id: str = "") -> None:
        buildings = self.ports.buildings()
        if buildings is not None:
            buildings.show_change(change_id, building_id)
        else:
            self.iface.messageBar().pushWarning(tr("通報"), tr("建物の状態の変化は建物ドックで開く（建物ドックを使用できない）"))

    def _category_names(self) -> dict:
        """The 用途 names by id (casefolded) of 共有の関心地域's categories (TBL_AREA_CATEGORY), as read."""
        book = self.host.org_areas
        return {c.id.casefold(): c.name for c in (book.categories if book is not None else [])}

    def _alerts_to_observations(self, feed, observations) -> None:
        """通知 ▸ 通報 with 観測記録: the reports highlighted there, and opened there."""
        feed.on_reported = observations.mark_reported
        feed.on_removed = observations.refresh_reported

        def open_reported(record_id: str) -> None:
            if not observations.with_records([record_id], lambda: open_read(record_id)):
                return  # opened once read (asked of a shared store, or no image chosen in 「観測記録」 yet)
            open_read(record_id)

        def open_read(record_id: str) -> None:
            o = observations.book.record(record_id) if observations.book else None
            if o is None:
                self.iface.messageBar().pushWarning(tr("通報"), plain_tip(tr("観測記録が見つからない（別の保存先か削除済み）: {i}").format(i=record_id)))
                return
            observations.show()
            observations.raise_()
            observations.open_record(o)

        feed.open_record = open_reported

        def open_log() -> None:
            dialog = observations.open_alerts(1)
            if dialog.log_button.isEnabled():
                dialog.read_log()

        feed.open_log = open_log

    def add_actions(self) -> None:
        feed_action = self.entry("notice_feed", "新着画像（ブラウザ）", "open_feed", name="SatObsNoticeFeed")
        feed_action.setToolTip(tr("新着画像をブラウザの大きな画面で（左で画像カタログの条件を決め、定期的に更新。カードから MIKAGE で開く）"))
        # 基礎情報 (2026-12-01): the named areas and their categories (also those of 建物's 用途) from the menu too.
        shared = self.entry("shared_areas", "地名・共有の関心地域", self.open_shared_areas, name="SatObsSharedAreas")
        shared.setToolTip(tr("地名と共有の関心地域の一覧と編集（関心地域・地点の「共有」タブ）"))
        imports = self.entry("shared_areas_import", "地名・共有の関心地域の取り込み…", self.import_shared_areas, name="SatObsSharedAreasImport")
        imports.setToolTip(tr("ファイル（Shapefile・GeoJSON・KML・GeoPackage など）やプロジェクトのレイヤーの地物から、"
                              "地名・共有の関心地域をまとめて追加・更新（「共有」タブの「その他 ▸ 取り込み…」と同じ）"))
        lists = self.entry("area_lists", "管理番号リスト…", self.open_area_lists, name="SatObsAreaLists")
        lists.setToolTip(tr("地名・共有の関心地域の管理番号のリストの作成と編集（画像カタログの範囲「管理番号リスト」で検索）"))
        categories = self.entry("area_categories", "地域・建物のカテゴリー…", self.open_area_categories, name="SatObsAreaCategories")
        categories.setToolTip(tr("地名・共有の関心地域のカテゴリーと建物の用途の一覧と追加・変更（全員が編集できる）"))
        rules = self.entry("image_join_rules", "結合ルール…", self.open_join_rules, name="SatObsImageJoinRules")
        rules.setToolTip(tr("分割されたシーンを 1 枚の画像（結合画像）にまとめるルールの一覧と編集。チームごとに使うルールは「チーム…」で選ぶ"))

    def open_shared_areas(self) -> None:
        """関心地域・地点 in front with its 「共有」 tab."""
        dock = self.docks.get("SatObsInterests")
        if dock is not None:
            dock.show_shared()

    def import_shared_areas(self) -> None:
        """基礎情報 ▸ 地名・共有の関心地域の取り込み…: the 「共有」 tab in front and its 「取り込み…」 window (tsudo 2026-12-07)."""
        dock = self.docks.get("SatObsInterests")
        if dock is None or not dock.show_shared() or dock.org.settings is None:
            self.iface.messageBar().pushWarning(tr("地名・共有の関心地域の取り込み"), tr(
                "共有の関心地域は使用できない（管理者に連絡: namedAreas）［E703］"))
            return
        dock.org.open_import()

    def open_area_lists(self, list_id=None):
        """The window 「管理番号リスト」 (`list_id` chosen), or why it cannot open in the message bar."""
        book = self.host.area_lists
        if book is None:
            return None
        if book.sources is None:
            self.iface.messageBar().pushWarning(tr("管理番号リスト"), tr(
                "管理番号リストの表が未設定（管理者に連絡: namedAreas.lists・listItems）［E703］"))
            return None
        if self.host.org_areas is not None:
            self.host.org_areas.want()
        return area_list_dialog.open_area_lists(book, self.host.org_areas, self.iface, self.window(), list_id,
                                                search_catalog=self.search_area_list)

    def search_area_list(self, list_id: str) -> None:
        """「画像カタログで検索」: the catalog in front, its 範囲 the list, searched."""
        catalog = self.docks.get("SatObsImageCatalog")
        if catalog is None:
            return
        catalog.search_area_list_id(list_id)

    def add_to_area_list(self, ids) -> None:
        """「共有」's 「管理番号リストに追加…」: the areas' 管理番号 added to a list asked for, the window opened on it."""
        book = self.host.area_lists
        if book is None:
            return
        bar = self.iface.messageBar()
        area_list_dialog.add_to_list(book, ids, self.window(), lambda list_id: self.open_area_lists(list_id),
                                     lambda m: bar.pushWarning(tr("管理番号リスト"), plain_tip(m)))

    def open_area_categories(self) -> None:
        """The categories of the named areas (TBL_AREA_CATEGORY; 建物's 用途 too), read when not read yet."""
        dock, book = self.docks.get("SatObsInterests"), self.host.org_areas
        panel = dock.org if dock is not None else None
        if panel is None or book is None:
            return
        s = book.settings
        if s is None or s.categories is None:
            self.iface.messageBar().pushWarning(
                tr("地域・建物のカテゴリー"), tr("カテゴリーの表が未設定（管理者に連絡: {key}）［E703］").format(key="namedAreas" if s is None else "namedAreas.categories"))
            return
        book.want()
        panel.open_categories()

    def open_join_rules(self):
        """「結合ルール…」 (core/image_join_rules.py): the rules' window, or why it cannot open in the message bar."""
        if getattr(self.context.config, "image_join_rules", None) is None:
            self.iface.messageBar().pushWarning(tr("結合ルール"), tr("結合ルールの表が未設定（管理者に連絡: imageJoinRules）［E703］"))
            return None
        from ..qgis_io.image_joins_io import keeper_of
        from ..ui.image_join_rules_dialog import JoinRulesDialog

        dialog = self.host.join_rules_dialog
        if dialog is None:
            catalog = self.docks.get("SatObsImageCatalog")
            changed = catalog.join_rules_changed if catalog is not None else keeper_of(self.context).forget_rules
            dialog = JoinRulesDialog(self.context, lambda: list(catalog.model.records) if catalog is not None else [], changed, self.window())
            self.host.join_rules_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.run()
        return dialog

    def text_operations(self) -> dict:
        if not self.context.config.image_catalogs:
            return {}
        docks = self.docks
        return {"catalog": lambda r, p: runs.catalog(docks["SatObsImageCatalog"], r, p)}

    def _layers_added(self, layers) -> None:
        for layer in layers:
            if layer.customProperty(FEATURE):
                self.iface.addCustomActionForLayer(self.host.similar_action, layer)

    def open_feed(self) -> bool:
        """
        新着画像 (the menu, toolbar and Ctrl+Alt+N): the 統合データ分析 page opened
        on its screen 「新着画像」 in the browser (a window of its own, on another screen).
        """
        page = self.ports.analysis_web()
        if page is None:
            self.iface.messageBar().pushWarning(tr("新着画像"), tr("統合データ分析（ブラウザ）を使用できない"))
            return False
        return page.open_page("feed")

    def unload(self) -> None:
        host = self.host
        if host.similar_action is not None:
            disconnect(QgsProject.instance().layersAdded, self._layers_added)
            self.iface.removeCustomActionForLayerType(host.similar_action)
            host.similar_action = None
        if host.feed_web is not None:
            host.feed_web.close_down()
            host.feed_web = None

    def unload_after_docks(self) -> None:
        close(self.host.join_rules_dialog)
        self.host.join_rules_dialog = None
        area_list_dialog.forget()
        if self.host.area_lists is not None:
            self.host.area_lists.deleteLater()
            self.host.area_lists = None
        if self.host.interests is not None:
            self.host.interests.deleteLater()
            self.host.interests = None
        if self.host.org_areas is not None:
            self.host.org_areas.deleteLater()
            self.host.org_areas = None

