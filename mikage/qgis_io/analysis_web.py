"""
「統合データ分析（ブラウザ）」: opens the bundled page of mikage-analysis
(web/analysis/) in the browser (the default one, or Chrome: browser_io.py), served by MIKAGE's small
web server on this PC (core/analysis_server.py), so it reads with MIKAGE's
settings file and sign-in. The server starts as MIKAGE reads a settings file
(without one, the first time the page is opened) and stops when the plugin is
unloaded: the page's address http://127.0.0.1:<analysisPort>/ is always the
same, so a bookmark, a page left open while QGIS starts again and a dashboard's
shared link …/dashboard/<ID> work without MIKAGE's menu. It listens on the
settings file's `analysisPort` (47632 when not set: the same on every PC, so
the links work on each one); while that one is taken (another QGIS), on another
free port. The page's
background maps are read through MIKAGE too (QGIS's network: its proxy and the
portal sign-in). The page reads the layers itself, from the browser, with
tokens MIKAGE gives it (core/analysis_direct.py: MIKAGE's process does not
carry its reads), through MIKAGE when it cannot. Dashboards are read and
written by MIKAGE (core/dashboards.py), with this PC's sign-in. A dashboard's panel asked in
words (言葉で作る) is written by 「ミカゲと話す」's model (dashboard_words_io.py); which part shows what a person wants to see (どう見せたい？)
is chosen by 部品の提案's small one (dashboard_propose_io.py), and a ticket's kind and title are told from a text by チケットの下書き's
(ticket_draft_io.py). A dashboard's 入力
parts (画像の評価, 判読済み・分担, …) have MIKAGE write what they say (core/dash_inputs, ui/dash_inputs_web.py); its
表示 parts ask MIKAGE what the page cannot read by itself (core/dash_views, ui/dash_views_web.py). The queries run on
the page are kept in this PC's profile (クエリの履歴, core/query_history.py). The same server gives 設定ファイル作成ツール, which
publishes the settings file to the portal (config_item_web.py).
"""
from __future__ import annotations

import os
from typing import Any, Callable, Optional

from ..core import edit_stamp, time_display
from ..core.analysis_direct import ANALYSIS_PORT, route_of
from ..core.analysis_server import BUILDER, AnalysisServer, PageFolder
from ..core.config_item import without_tokens
from ..core.dashboards import Dashboards
from ..core.jsonc import load_jsonc
from ..core.query_history import QueryHistory
from ..core.spatial_etl_jobs import EtlJobs
from . import browser_io, network
from .config_item_web import builder_page, config_page
from .dashboard_propose_io import DashboardPropose
from .dashboard_words_io import DashboardWords
from .settings import auth_for, cached_config, profile_folder
from .ticket_draft_io import TicketDraft

#: The page, its parts in assets/ beside it (scripts/import_mikage_analysis.py copies them from a build of mikage-analysis).
PAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "analysis", "index.html")
#: Start the server as a settings file is read (the tests turn it off: tests/conftest.py).
AUTOSTART = True


def settings_of(source: str, text: Optional[str]) -> dict:
    """
    The settings file as the page reads it: {name, config, problem}. `text`:
    as read from a URL (else the file is read again); the cached copy when a
    URL could not be read. Tokens are left out (the page reads through MIKAGE).
    """
    name = os.path.basename(source.split("?", 1)[0].rstrip("/")) or source
    if not source:
        return {"name": "", "config": None, "problem": "MIKAGE に設定ファイルなし（MIKAGE の「設定…」で選択）"}
    try:
        if text is None and not source.lower().startswith(("http://", "https://")):
            with open(source, encoding="utf-8-sig") as f:
                text = f.read()
        if text is not None:
            return {"name": name, "config": without_tokens(load_jsonc(text)), "problem": ""}
    except (OSError, ValueError) as error:
        return {"name": name, "config": None, "problem": f"設定ファイルは読み込み不可（{error}）"}
    cached = cached_config(source)
    if cached is not None:
        return {"name": name, "config": cached[0], "problem": ""}
    return {"name": name, "config": None, "problem": "設定ファイルが未取得（しばらく待って開き直す）"}


class ContextDashboardEnv:
    """
    ダッシュボード's tables (TBL_DASHBOARD, its コメント, 変更履歴 and 編集中の人, 共通の指標) with a PluginContext's settings file and sign-in
    (core/dashboards.DashboardEnv). `allows`: whether the roles (担当) in use have a feature, none has without.
    """

    def __init__(self, context, show_on_map: Optional[Callable[[str, list], dict]] = None, allows: Optional[Callable[[str], bool]] = None):
        self.context = context
        self._allows = allows
        #: 「MIKAGE の地図で見る」 (core/dashboards.Dashboards.show; ui/dashboard_map.py), None without.
        if show_on_map is not None:
            self.show_on_map = show_on_map

    def source(self):
        config = self.context.config
        if config is None or config.dashboards is None:
            return None, "設定ファイルに dashboards（ダッシュボードの表）なし。管理者に連絡"
        return config.dashboards, ""

    def comments(self):
        return getattr(self.context.config, "dashboard_comments", None)

    def revisions(self):
        return getattr(self.context.config, "dashboard_revisions", None)

    def editing(self):
        return getattr(self.context.config, "dashboard_editing", None)

    def metrics(self):
        return getattr(self.context.config, "dashboard_metrics", None)

    def allows(self, feature: str) -> bool:
        # (A thread of the server's: the roles are a list of codes, nothing of Qt.)
        return self._allows is not None and self._allows(feature)

    def client(self):
        # (A thread of the server's: MIKAGE's client, as in a task.)
        return self.context.esri()

    def user(self) -> str:
        return edit_stamp.user_name()

    def teams(self) -> list[str]:
        """The person's チーム and those above them (whom a dashboard is shared with)."""
        from ..core.request.api import user_teams

        config = self.context.config
        return user_teams(self.client(), config.request_stores if config is not None else [], self.user())[1]


class AnalysisWeb:
    """
    The server for 「統合データ分析（ブラウザ）」 of a PluginContext. `feed`:
    gives 新着画像's addresses (core/feed.Feed) when the server starts, None without.
    `show_on_map`: a dashboard's 「MIKAGE の地図で見る」 (ui/dashboard_map.py), None without.
    `inputs`: gives the dashboards' 入力 addresses (core/dash_inputs.Inputs) when the server starts, None without.
    `views`: gives the dashboards' 表示 addresses (core/dash_views.Views) when the server starts, None without.
    `allows`: whether the roles (担当) in use have a feature (who changes 共通の指標 and hands over somebody else's dashboard), None: nobody.
    """

    def __init__(self, context, feed: Optional[Callable[[], Any]] = None,
                 show_on_map: Optional[Callable[[str, list], dict]] = None, inputs: Optional[Callable[[], Any]] = None,
                 views: Optional[Callable[[], Any]] = None, allows: Optional[Callable[[str], bool]] = None):
        self.context = context
        self.feed = feed
        self.inputs = inputs
        self.views = views
        self.server: Optional[AnalysisServer] = None
        self.dashboards = Dashboards(ContextDashboardEnv(context, show_on_map, allows))
        self.words = DashboardWords(context)
        self.propose = DashboardPropose(context)
        self.ticket_draft = TicketDraft(context)
        #: 空間 ETL's window: ArcGIS Pro's Python of the settings file (`spatialEtl`) runs the pipelines.
        self.etl = EtlJobs(lambda: context.config.spatial_etl if context.config is not None else None)
        #: クエリの履歴: the SQL and SPARQL run on the page, in this PC's profile (read and written as the page asks).
        self.history = QueryHistory(os.path.join(profile_folder(), "query_history.sqlite"))
        #: 設定ファイル作成ツール's 「公開…」 (`configItem`: the settings file kept on the portal).
        self.config_item = config_page(context)
        #: The settings the page is given, taken on the main thread (each time MIKAGE reads its settings file).
        self._settings = {"name": "", "config": None, "problem": ""}
        context.configChanged.connect(self._take_settings)

    def _take_settings(self) -> None:
        c = self.context
        self._settings = settings_of(c.source or "", c.config_text)

    def _page_settings(self) -> dict:
        # (A thread of the server's.) The person's 時刻の表示 too (日本時間・UTC, core/time_display.py): the page shows
        # and reads its times in it (as it opens); whether QGIS's map takes a dashboard's shapes (「MIKAGE の地図で見る」).
        # Whether a panel may be asked in words (「ミカゲと話す」's model set up and used): the page shows 言葉で作る;
        # whether どう見せたい？ may (部品の提案's); whether 新規チケットの「文章から仮入力」 has a model (チケットの下書き's).
        # Whether the page reads the servers itself (`analysisDirect`, core/analysis_direct.py); whether a dashboard's 入力
        # parts can write through MIKAGE (core/dash_inputs); whether their 表示 parts can ask MIKAGE (core/dash_views).
        config = self.context.config
        return {**self._settings, "timeZone": time_display.choice(), "qgisMap": callable(getattr(self.dashboards.env, "show_on_map", None)),
                "words": self.words.offered, "propose": self.propose.offered, "ticketDraft": self.ticket_draft.offered,
                "direct": config is not None and config.analysis_direct, "inputs": self.inputs is not None, "views": self.views is not None,
                "history": True,
                "etl": config is not None and config.spatial_etl is not None,
                # 「ログ分析」 (core/dash_views/logs.py), for the portal's 「開発者グループ」.
                # 「チケット」 (core/tickets), written through MIKAGE.
                "tickets": config is not None and config.tickets is not None and self.inputs is not None,
                # 「ナレッジ」 (core/knowledge), the same way.
                "knowledge": config is not None and config.knowledge is not None and self.inputs is not None,
                # 「データ管理」 (core/data_manage), for the role 管理者.
                "dataManage": config is not None and config.data_changes is not None and self.inputs is not None and self.dashboards.env.allows("data.manage"),
                # 「外形の入力」 (core/dash_inputs/outline.py), for those who record.
                "outline": config is not None and self.inputs is not None and self.views is not None and self.dashboards.env.allows("observations.record"),
                "logs": config is not None and self.views is not None and self.dashboards.env.allows("logs.read")}

    def _route(self, url: str, renew: bool, referer: str) -> dict:
        # (A thread of the server's.) How the page reads a layer of the settings: directly with a token of the page's own,
        # or through MIKAGE (a saml portal, the person's authentication configuration, a server down); a layer whose dates
        # are converted is direct too, with its zone (the page converts them).
        config = self.context.config
        return route_of(url, referer, renew, on=config is not None and config.analysis_direct, down=self.context.offline.down,
                        authcfg=auth_for)

    def _ask(self, url: str, params: dict) -> dict:
        # (A thread of the server's: MIKAGE's client, as in a task: sign-in, proxy, time zones, offline copies.)
        return self.context.esri().ask(url, params)

    def _fetch(self, url: str, allowed: Callable[[str], bool]) -> bytes:
        # (A thread of the server's.) A background map of the settings: core/analysis_server.py checked the address, and
        # `allowed` checks each address the map's server redirects it to (#545).
        return network.get_bytes(url, auth_for(url), allowed)

    def start(self) -> AnalysisServer:
        """Starts the server (once), on the settings file's `analysisPort`."""
        if not os.path.isfile(PAGE):
            raise FileNotFoundError(PAGE)
        self._take_settings()
        if self.server is None:
            config = self.context.config
            port = config.analysis_port if config is not None else ANALYSIS_PORT
            feed = self.feed() if self.feed is not None else None
            inputs = self.inputs() if self.inputs is not None else None
            views = self.views() if self.views is not None else None
            folder = PageFolder(PAGE)
            self.server = AnalysisServer(folder.page, self._page_settings, self._ask, port, self._fetch, feed, self.dashboards, self.words,
                                         self._route, inputs, views, self.etl, self.propose, self.history, folder.part,
                                         builder_page, self.config_item, self.ticket_draft)
        return self.server

    def open(self, view: str = "") -> str:
        """
        Starts the server (once) and opens the page in the browser chosen (qgis_io/browser_io.py: the default
        browser, or Chrome) on the screen `view` (新着画像 `feed`, a dashboard `dashboard/<ID>`); gives its address.
        """
        url = self.start().url + (f"#{view}" if view else "")
        browser_io.open_url(url)
        return url

    def open_builder(self) -> str:
        """設定ファイル作成ツール in the browser, served by MIKAGE (it then publishes to the portal); gives its address."""
        builder_page()  # (not in this MIKAGE: said now, not by an empty page)
        url = self.start().url.rstrip("/") + BUILDER
        browser_io.open_url(url)
        return url

    def stop(self) -> None:
        try:
            self.context.configChanged.disconnect(self._take_settings)
        except (TypeError, RuntimeError):
            pass
        self.words.cancel()
        self.propose.cancel()
        self.ticket_draft.cancel()
        self.etl.stop()
        if self.server is not None:
            self.server.stop()
            self.server = None
