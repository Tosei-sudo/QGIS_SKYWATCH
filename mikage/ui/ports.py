"""
The ports (窓口) between features (docs/architecture.md): what one feature's dock may ask of
another's, and the notices (PluginEvents) one sends when something changed that others show.

A dock never gets another feature's dock to reach into: it gets a function giving that
feature's port (None while there is none: not made, or not in the roles in use where the
plugin says so), and calls only what the port's Protocol lists. The plugin's features set
the functions in `Ports` (mikage/features); the docks are the ports' implementations today.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Protocol, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal


class ObservationsPort(Protocol):
    """観測記録 (ui/observation_dock.py)."""

    #: The records read (core/obs/model.ObservationBook), None before a store is chosen.
    book: Any
    #: 通報's lines and rows of a building's state change opened in 「建物」 (CHANGE_ID, BUILDING_ID or ''), set where
    #: 建物 is (features/images.py); None without it.
    open_building_change: Any
    #: The 用途 names by id (casefolded; TBL_AREA_CATEGORY) for 通報's buildings (`kind` 建物 > 格納庫); None: the ids.
    building_categories: Any

    def list_catalog_images(self, images: list, replacing: Sequence[str] = ()) -> Any:
        """
        Images of a catalog without their files, listed to record on (None: no store or no image id);
        those of `replacing` listed before go off the list (「前の画像を閉じる」).
        """

    def unlist_catalog_images(self, image_ids: Sequence[str]) -> int:
        """Images listed without their files taken off the list, their records kept (「前の画像を閉じる」): how many were on it."""

    def listed_layer(self, image_id: str) -> Any:
        """The footprint's layer of an image listed without its file (「ファイルなしの画像」; the catalog's 「向き」), None for none."""

    def with_records(self, ids: Sequence[str], then: Callable[[], Any]) -> bool:
        """True when those records are read; else read first, `then` once they are."""

    def open_record(self, o: Any) -> None:
        """The record shown in the dock's form."""

    def open_record_id(self, record_id: str) -> None:
        """The record of an id (read first when not here) shown in the form, the dock in front (組織's linked items)."""

    def open_thing(self, object_id: str) -> None:
        """A thing's flow shown under the list, the dock in front (組織's linked items)."""

    def open_member(self, member_id: str) -> bool:
        """A known individual (MEMBER_ID) opened in 「分類体系の編集」; False when it is not in the classification."""

    def open_class(self, class_id: str) -> bool:
        """A class (CLASS_ID) opened in 「分類体系の編集」; False when it is not in the classification."""

    def records_of_building(self, building_id: str, then: Callable[[list], Any], failed: Callable[[str], Any]) -> bool:
        """The records at a building (建物台帳's BUILDING_ID), not deleted, the newest image first; False without a store."""

    def mark_reported(self, ids) -> None:
        """Records reported (通報) highlighted."""

    def refresh_reported(self) -> None:
        """The highlights of the reported records again (one was taken back)."""

    def open_alerts(self, tab: int = 0) -> Any:
        """「通報文の作成」 (0) or 「通報記録の確認」 (1)."""

    def do(self, description: str, work: Callable[[Any], Any], after: Optional[Callable[[Any], None]] = None, watch: bool = False,
           failed: Optional[Callable[[str], None]] = None, read: bool = False, ended: Optional[Callable[[Optional[str]], None]] = None,
           changed: Optional[Callable[[Any], bool]] = None) -> Any:
        """
        work(book) in the book's order (at once for the local store, else in a task; `read`: it only reads); `ended` is told
        once it is over (None, or why it failed). The dashboards' 入力 change the book through it (ui/dash_inputs_web.py).
        """

    def my_names(self) -> list:
        """Oneself: the 「記録者」 name and the user name."""

    def written_outside(self, part: str, image_ids: Sequence[str]) -> None:
        """The dashboards' 入力 wrote (`part`): what the dock shows of those images read again."""

    def open_image(self, image_id: str, name: str = "", image_time: Optional[int] = None, then: Optional[Callable[[], Any]] = None) -> bool:
        """A record's image recorded on: gone to when open, else opened (catalog, or listed without its file); `then` once it is."""

    def go_to_record(self, o: Any, quiet: bool = False) -> bool:
        """The map on a record of the image shown."""

    def event_items(self, records: Optional[list] = None) -> list:
        """The chosen records (or `records`) as items of an event (core/events.LinkItem)."""

    def image_event_items(self) -> list:
        """The image shown as an item of an event ([] for none)."""

    def reference_targets(self, type_: str, records: Optional[list] = None) -> list:
        """The chosen records, or their things, to link infos to (core/reference_info.LinkTarget)."""

    def selected_records(self) -> list:
        """The living records of the rows chosen in its list (a thing's row: all its records), each once (ダッシュボードの「MIKAGE と連動」)."""

    def show(self) -> None: ...

    def raise_(self) -> None: ...


class CatalogPort(Protocol):
    """画像カタログ (ui/catalog_dock.py)."""

    def choose_folder(self, mapping) -> Optional[str]: ...

    def event_items(self, records: Any = None) -> list:
        """The chosen images as items of an event (core/events.LinkItem)."""

    def choose_images(self, record, files: list, more: bool) -> Optional[list]: ...

    def drawn_shape(self) -> Optional[list]: ...

    def open_image_id(self, text: str, then=None, missing=None) -> Any:
        """An image opened by its id (開いた画像の履歴, else the catalogs)."""

    def show_event_records(self, catalog, records, text: str) -> None:
        """The records listed, with what they are in the status line, the dock in front."""

    def search_area_period(self, start: str, end: str, corners: Optional[list] = None, anywhere: bool = False,
                           sensor: Optional[str] = None, extent: bool = False) -> None:
        """
        Searched over a period (its days, "" open) and an area (its corners; `anywhere`: none; `extent`: the map's
        extent without corners), the dock in front; `sensor`: the センサー box's (several separated by 「、」; "" every
        sensor; None as it is).
        """

    def show_image_ids(self, ids: list, title: str = "") -> None:
        """The images of these ids listed (in a task), the dock in front."""

    def open_catalog_records(self, catalog, records) -> list:
        """Images of a catalog's records opened (as from the list); [] while those over the network are read first."""

    def open_then(self, catalog, records, then, missing, keep_previous: bool = False) -> None:
        """open_catalog_records, then `then(layers)` or `missing()`: at once, or once the images over the network are read."""

    def open_records_of(self, groups: list) -> list:
        """Several catalogs' records ((catalog, records) each) opened together (「前の画像を閉じる」 closes none of them)."""

    def open_image_ids(self, ids: list) -> None:
        """Images opened by several ids at once (looked up in a task, opened together as from the list)."""

    def orient_map(self, layers: list) -> str:
        """「投影法を画像に合わせる」・「向き」 of the dock for images opened elsewhere (新着画像 of the page); what was done."""

    def orient_listed(self, record, catalog, dock, image_id: str) -> str:
        """「向き」 for an image listed in 観測記録 (`dock`) without its file; what was done ("" for nothing)."""

    def set_map_view(self, orientation: Optional[str] = None, match: Optional[bool] = None) -> None:
        """「向き」・「投影法を画像に合わせる」 of the dock chosen elsewhere (None: as it is)."""

    def zoom_to_layers(self, layers) -> None:
        """The map moved to the images, whole in the view as it is turned."""

    def sensor_values(self) -> Optional[list]:
        """The sensors the catalog chosen lists (none before they are read); None when it has no sensor attribute."""

    def catalogs(self) -> list:
        """The catalogs it lists (the settings file's shown now)."""

    def join_rules_changed(self) -> None:
        """The 結合ルール or a team's choice of them changed: the joined images by rules made again, the list marked again."""

    def search_every(self, start: str, end: str, corners: Optional[list], catalogs: list,
                     sensors_for: Callable[[Any, Optional[list]], Any], done: Callable[[list], None]) -> None:
        """
        画像検索 in each of `catalogs` behind the screen (period, corners or the map's extent, each one's sensors from
        `sensors_for`); `done([(catalog, records, how many match, "" or why not), …])` once all are read.
        """

    def catalog_label(self, catalog) -> str:
        """A catalog's name as it lists it."""


class RequestsPort(Protocol):
    """撮像依頼 (ui/request_dock.py)."""

    #: Whether the ledger was read.
    loaded: bool
    #: The requests read (none before).
    requests: list
    #: Whether there is a ledger to save to (`requestStores`).
    store: Any

    def requests_from_areas(self, areas: list) -> Any:
        """Its form opened with a request of each organisation's area (共有の関心地域's 「撮像依頼…」), the dock in front."""

    def request_from_outline(self, name: str, rings: list, note: str = "") -> Any:
        """Its form opened with a new request over an outline (建物's 「この建物で依頼…」), the dock in front."""

    def follow_area(self, area_id: Any, then: Optional[Callable[[Any], Any]] = None, show: bool = True) -> bool:
        """An area saved with a new shape (or a list of 管理番号): its requests take it at once, what was done shown (地域の形に合わせる)."""

    def reload(self, then=None, failed=None) -> None: ...

    def select(self, ids) -> None: ...

    def selected(self) -> list: ...

    def event_items(self) -> list:
        """The chosen requests as items of an event (core/events.LinkItem)."""

    def from_plan(self, ops: list, sats: list, targets: list, fill: Optional[dict] = None) -> Any:
        """Its form opened with 臨時 requests of the imaging plan's opportunities (「臨時依頼を作成」); `fill`: fields set on each."""

    def show(self) -> None: ...

    def raise_(self) -> None: ...


class SatellitesPort(Protocol):
    """The satellites of the imaging plan's catalog (撮像計画)."""

    def read(self, then: Callable[[list], Any], failed: Optional[Callable[[str], Any]] = None) -> None:
        """The satellites, read once (`then(list)`), or why not (`failed(text)`)."""

    def known(self) -> list:
        """The satellites as read so far (none before)."""


class PlanFilesPort(Protocol):
    """撮像計画ファイル出力 (features/requests.py): what the dashboards' 入力 part of the same name tells it."""

    def written_outside(self) -> None:
        """The day's files written from the page: 撮像依頼・撮像予定 read again, the dock's own day said to be stale."""


class OrgAreasPort(Protocol):
    """共有の関心地域 (qgis_io/org_areas_io.OrgAreaBook): the named area layer's rows."""

    #: The settings (core/named_areas.NamedAreaSettings), None without the layer; the rows read (None before).
    settings: Any
    areas: Optional[list]
    loading: bool
    #: The categories (TBL_AREA_CATEGORY, core/named_areas.AreaCategory) as read (none before): the buildings' uses too.
    categories: list
    #: The countries (code, name) as read (none before): 組織台帳's 国 too.
    countries: list

    def load(self, then: Optional[Callable[[], Any]] = None) -> None: ...

    def want(self) -> None: ...

    def shapes(self, areas: list, done: Callable[[list], Any], failed: Callable[[str], Any] = ...) -> None:
        """The areas with their shapes (a place name's read when asked)."""

    def at_point(self, lon: float, lat: float, done: Callable[[list], Any], failed: Callable[[str], Any]) -> bool:
        """The areas holding a point, with their shapes, the smallest first."""

    def find_id(self, area_id: str) -> Any: ...


class EventsPort(Protocol):
    """イベント (ui/events_dock.py)."""

    def offer(self, anchor, items: Callable[[], Sequence]) -> Any:
        """「イベントに追加」's menu under `anchor` for the items (images, records, requests)."""

    def with_open_events(self, then: Callable[[list], Any]) -> None:
        """`then` with the events 対応中, the one chosen in the dock first (read first when not read; [] when they cannot be)."""

    def references_changed(self, event_ids: Sequence[str]) -> None:
        """Infos linked to these events (or taken off) in 参考情報: its tab 「参考情報」 read again."""

    def show_event(self, event_id: str) -> None:
        """An event chosen in the dock (read first when not listed), the dock in front (組織's linked items)."""

    def reload(self, then: Optional[Callable[[], None]] = None, keep: Optional[str] = None) -> None:
        """The events and links read again (ダッシュボードの入力 wrote them), the event chosen kept."""


class ReferencesPort(Protocol):
    """参考情報 (ui/reference_dock.py)."""

    def reload(self, then: Optional[Callable[[], None]] = None, keep: Optional[str] = None) -> None:
        """The infos read again (ダッシュボードの入力 wrote them), the info chosen kept."""

    def can_link(self) -> bool:
        """Whether infos can be linked (`referenceInfo.links`)."""

    def offer_link(self, targets: Sequence, parent=None, then: Optional[Callable[[], Any]] = None) -> Any:
        """「参考情報に紐付け…」: infos chosen (or a new one) linked to the items (core/reference_info.LinkTarget)."""

    def show_infos(self, infos: Sequence, what: str) -> None:
        """The infos listed on their own (an image's), the dock in front."""

    def show_info_ids(self, ids: Sequence[str], what: str) -> None:
        """The infos of these ids read and listed on their own, the dock in front (組織's linked items)."""

    def show_for_items(self, items: Sequence[tuple[str, str]], what: str) -> None:
        """The infos linked to these items ((type, id)) listed, the dock in front."""

    def infos_for_items(self, items: Sequence[tuple[str, str]], then: Callable[[list], Any],
                        failed: Optional[Callable[[str], Any]] = None) -> bool:
        """The links of these items with their infos ([(link, info)]); False without the link table."""

    def unlink(self, links: Sequence, then: Optional[Callable[[], Any]] = None) -> None: ...


class BuildingsPort(Protocol):
    """建物 (ui/buildings_dock.py): the building ledger."""

    def show_building(self, building_id: str, known: Any = None) -> None:
        """A building shown and chosen in the dock (見通し's 「建物ドックで開く」)."""

    def building_at(self, lon: float, lat: float) -> None:
        """The building holding a point chosen in the dock."""

    def event_items(self) -> list:
        """The chosen building as an item of an event (core/events.LinkItem), [] for none."""

    def links_changed(self, building_ids: Sequence[str]) -> None:
        """These buildings linked elsewhere (an event, an info): what is shown under the list read again."""

    def show_change(self, change_id: str, building_id: str = "") -> None:
        """The building of a change (TBL_BUILDING_CHANGE's CHANGE_ID: 通報's row of a building) shown and chosen."""


class OrganizationsPort(Protocol):
    """組織台帳 (qgis_io/organizations_io.OrgLedger): the organisations and their links, for each item's 「組織」."""

    #: The settings (core/organizations.OrgSettings), None without the table; the book as read (None before).
    settings: Any
    book: Any
    loading: bool
    has_links: bool
    #: An organisation shown in the 「組織」 dock (None without the dock).
    show_org: Optional[Callable[[str], Any]]
    changed: Any

    def want(self) -> None: ...

    def load(self, then: Optional[Callable[[], Any]] = None) -> None: ...

    def status_text(self) -> str: ...

    def save_org(self, o: Any, done: Callable[[Any], Any], failed: Callable[[str], Any]) -> None: ...

    def save_links(self, links: Sequence, done: Callable[[list], Any], failed: Callable[[str], Any]) -> None: ...

    def delete_links(self, links: Sequence, done: Callable[[int], Any], failed: Callable[[str], Any]) -> None: ...


class ShadowPort(Protocol):
    """影から高さ (ui/shadow_dock.py): 「立体の編集」 takes its last height as the ridge."""

    def last_height(self) -> Optional[tuple]:
        """The last height measured (m) and the image it was measured on ("" unknown); None before one."""


class SarSimPort(Protocol):
    """SAR シミュレーション (ui/sar_sim_dock.py): opened from an imaging plan's candidate and from a building (the role checked)."""

    def from_opportunity(self, op: Any, name: str = "", centre: Optional[tuple] = None) -> None:
        """A candidate's look and, with its target's middle (lon, lat), the area about it."""

    def around(self, lon: float, lat: float, name: str = "") -> None:
        """The area about a place (a building's middle)."""


class NoticesPort(Protocol):
    """通知 (ui/notices_dock.py)."""

    #: Its tab チケット (ui/ticket_feed.TicketFeed): where a ticket opens, the looks with the dock closed (features/tickets.py).
    tickets: Any
    #: Its tab ナレッジ (ui/knowledge_feed.KnowledgeFeed): where an article opens, the looks with the dock closed (features/knowledge.py).
    knowledge: Any

    def add_plan_notice(self, reminder, text: str, now: Optional[float] = None) -> None: ...

    def show_tickets(self) -> None:
        """The dock in front on its tab チケット."""

    def show_knowledge(self) -> None:
        """The dock in front on its tab ナレッジ."""


class KnowledgePort(Protocol):
    """ナレッジ (ui/knowledge_screens.KnowledgeScreens): its articles at hand, their window beside a dock, 「実例に追加」."""

    #: Whether the settings file has it; the articles kept (qgis_io/knowledge_shelf.KnowledgeShelf: fitting・rules・article・want・changed).
    usable: bool
    shelf: Any

    def open_class(self, title: str, kinds: Sequence[str], member: str = "", both: str = "", choice: Optional[tuple] = None, article: str = "",
                   beside: Any = None, clear: Any = None) -> None:
        """The articles for a class (or for several, one that compares them on top); `choice`: of the record form's; `clear`: not to be covered."""

    def follow(self, title: str, kinds: Sequence[str], member: str, both: str, choice: tuple) -> None:
        """The record form has another class now: the window opened from it goes with it."""

    def form_closed(self) -> None: ...

    def open_rules(self, kind: str = "", beside: Any = None) -> None:
        """The 分類のルール for a class (all of them without one)."""

    def open_article(self, article: str, beside: Any = None) -> None: ...

    def close_window(self) -> None: ...

    def add_example(self, o: Any, image: Callable[[], Any], open_image: Callable[[Callable[[], Any]], Any], said: Callable[[str], Any]) -> Any:
        """「実例としてナレッジに追加」 of a record: its window."""


def _none():
    return None


class AnalysisPort(Protocol):
    """データ分析 (ui/analysis_dock.py): ミカゲと話す's 「データ分析で開く」."""

    #: The tables read (none before 「更新」).
    tables: Any
    conditions: dict

    def refresh(self) -> None: ...

    def edit_condition(self, name: str, condition: str) -> None: ...

    def set_sql(self, sql: str) -> None: ...

    def show(self) -> None: ...

    def raise_(self) -> None: ...


class InterestsPort(Protocol):
    """個人の関心地域・地点 (qgis_io/interests_io.InterestBook): the person's own items (their dock, the map, the 新着画像 cards)."""

    def load(self, then: Optional[Callable[[], None]] = None) -> None:
        """The items read again (in a task), `changed` once read."""


class AnalysisWebPort(Protocol):
    """統合データ分析（ブラウザ） (features/analysis.py)."""

    def open_page(self, view: str = "") -> bool:
        """
        The page in the browser (qgis_io/browser_io.py) on one of its screens (`feed`: 新着画像, `tickets/TKT-000123`: a
        ticket, `knowledge/KN-7Q3KD9XM`: an article, `data-manage/merge/<分類 ID>`: 分類の統合); False when it cannot open.
        """

    def open_builder(self) -> None:
        """設定ファイル作成ツール in the browser, from the same server. Raises OSError when it cannot open."""


class Ports:
    """Each feature's port as the plugin's features set it (a function: the port, or None)."""

    def __init__(self):
        self.observations: Callable[[], Optional[ObservationsPort]] = _none
        #: The AI results of the image recorded on (ui/ai_results_feed.AiResultsFeed, made by features/ai.py), None without.
        self.ai_results: Callable[[], Any] = _none
        self.catalog: Callable[[], Optional[CatalogPort]] = _none
        self.requests: Callable[[], Optional[RequestsPort]] = _none
        self.events: Callable[[], Optional[EventsPort]] = _none
        self.references: Callable[[], Optional[ReferencesPort]] = _none
        self.buildings: Callable[[], Optional[BuildingsPort]] = _none
        self.organizations: Callable[[], Optional[OrganizationsPort]] = _none
        self.notices: Callable[[], Optional[NoticesPort]] = _none
        self.knowledge: Callable[[], Optional[KnowledgePort]] = _none
        self.satellites: Callable[[], Optional[SatellitesPort]] = _none
        #: 撮像計画ファイル出力 (the dashboards' 入力 part wrote the day's files).
        self.plan_files: Callable[[], Optional[PlanFilesPort]] = _none
        self.org_areas: Callable[[], Optional[OrgAreasPort]] = _none
        self.interests: Callable[[], Optional[InterestsPort]] = _none
        self.analysis: Callable[[], Optional[AnalysisPort]] = _none
        self.shadow: Callable[[], Optional[ShadowPort]] = _none
        self.sar_sim: Callable[[], Optional[SarSimPort]] = _none
        #: 統合データ分析（ブラウザ） (features/analysis.py): its page opened on a screen.
        self.analysis_web: Callable[[], Optional[AnalysisWebPort]] = _none
        #: 新着画像（ブラウザ）'s addresses on that page (core/feed.Feed, made by features/images.py), None without.
        self.feed: Callable[[], Any] = _none


class PluginEvents(QObject):
    """What changed, for the features that show it (Qt signals: heard at once, in the order connected)."""

    #: 撮像依頼 written or changed by another dock (撮像計画ファイル出力): the requests as read there, or None (read again).
    requests_changed = pyqtSignal(object)
    #: The 「撮像依頼」 dock read the ledger (共有の関心地域 counts each area's requests again).
    requests_read = pyqtSignal()
