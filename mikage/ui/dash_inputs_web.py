"""
ダッシュボードの入力 (core/dash_inputs) in QGIS: what the 入力 parts of the
統合データ分析 page's dashboards need of MIKAGE (InputEnv).

* The page's requests come in threads of the page's server. Reads and
  writes of the tables run there, as in a task; what changes 観測記録's book
  (a review taken, finished, sent back) goes through the dock's own queue
  (ObservationDock.do: one after another, the slow server's order) and is
  waited for; what touches QGIS (the docks, the map) is handed to QGIS's main
  thread (`MainThread`).
* The person is MIKAGE's (editTracking's user name, the 記録者 name) and the
  roles in use (担当) allow the same as in QGIS.
* After a write the docks showing it read it again (REREAD: one line per
  part; 観測記録's dock through written_outside); 「画像を開く」 opens the image
  there and brings QGIS in front.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Sequence

from ..core import edit_stamp
from ..core.dash_inputs import Inputs
from ..core.dash_inputs.common import AreaPart, InputError
from ..qgis_io.closing import delete_later
from ..qgis_io.reviews_io import choices_of, whole_unseen
from .feed_web import MainThread, bring_to_front

#: How long a change of the book is waited for (s): a slow server's queue.
RUN_S = 120
#: How long QGIS's main thread is waited for a small thing (s).
WAIT_S = 20


def _observations(ports: Any, part: str, ids: list) -> None:
    dock = ports.observations()
    if dock is not None:
        dock.written_outside(part, ids)


def _plan_files(ports: Any, part: str, ids: list) -> None:
    """撮像計画ファイル出力 written from the page: the 「撮像依頼」・「撮像予定」 docks read again, the dock's day is told it is stale."""
    port = ports.plan_files()
    if port is not None:
        port.written_outside()


def _requests(ports: Any, part: str, ids: list) -> None:
    """撮像依頼（簡易）: 撮像依頼's dock reads its ledger again (once it was read)."""
    dock = ports.requests()
    if dock is not None and getattr(dock, "store", None) is not None and dock.loaded:
        dock.reload()


def _knowledge(ports: Any, part: str, ids: list) -> None:
    """ナレッジ: an article published, sent back or checked in the page: the articles at hand and 通知 ▸ ナレッジ asked again."""
    knowledge = ports.knowledge()
    if knowledge is not None and knowledge.shelf.read:
        knowledge.shelf.reload()
    notices = ports.notices()
    if notices is not None and notices.knowledge.rows:
        notices.knowledge.poll(force=True)


#: What QGIS reads again after a part wrote (on QGIS's main thread): part → fn(ports, part, image or
#: record ids). One line per part (a part writing nothing QGIS shows has none).
REREAD: dict[str, Callable[[Any, str, list], None]] = {
    # 段 1
    "review": _observations,
    "work": _observations,
    "check": _observations,

    # 段 2
    "reference": lambda ports, part, ids: ports.references() and ports.references().reload(),
    "events": lambda ports, part, ids: ports.events() and ports.events().reload(),
    "approval": lambda ports, part, ids: ports.requests() and ports.requests().reload(),
    "interests": lambda ports, part, ids: ports.interests() and ports.interests().load(),

    # 段 3 (観測記録の直し, 観測記録の作成: written through the dock's own queue, which draws again)
    "alert": _observations,
    "request": _requests,

    # 追加の部品
    "request_board": _requests,
    "org_areas": lambda ports, part, ids: ports.org_areas() and ports.org_areas().load(),
    "plan_files": _plan_files,
    "knowledge": _knowledge,
    # 「データ管理」 (分類の統合): the classification, and the records of the classes it changed.
    "data_manage": _observations,
}


class DashInputsWeb:
    """
    The InputEnv of a plugin (core/dash_inputs/common.py): its settings and
    client, the docks (`ports`: ui/ports.Ports; 観測記録's dock is
    ports.observations(), None without) and the roles (`allows`). `inputs`:
    the page's addresses.
    """

    def __init__(self, iface, context, ports: Any, allows: Callable[[str], bool]):
        self.iface, self.context = iface, context
        self.ports, self._allows = ports, allows
        self.main = MainThread()
        #: The 表示の窓口 (core/dash_views.Views; ui/dash_views_web.DashViewsWeb sets it).
        self.dash_views: Any = None
        self.inputs = Inputs(self)

    def close_down(self) -> None:
        """The plugin unloaded (the page's server stops with features/analysis.py); 「データ管理」's work goes on another time (続きから)."""
        self.ports = None
        if self.inputs.kept.get("data_manage"):
            from ..core.dash_inputs import data_manage

            data_manage.stop(self.inputs.kept)
        delete_later(self.main)

    def dock(self) -> Any:
        """観測記録's dock (None without)."""
        return self.ports.observations() if self.ports is not None else None

    # ---- InputEnv ----------------------------------------------------------------------------------

    def ready(self) -> Optional[str]:
        if self.context.loading:
            return "MIKAGE が設定ファイルを読み込み中（しばらく待って更新）"
        if self.context.config is None:
            return "MIKAGE に設定ファイルなし（MIKAGE の「設定…」で選択）"
        return None

    def config(self) -> Any:
        return self.context.config

    def client(self) -> Any:
        # (A thread of the server's: MIKAGE's client, as in a task.)
        return self.context.esri()

    def user(self) -> str:
        return edit_stamp.user_name()

    def names(self) -> list[str]:
        dock, user = self.dock(), self.user()
        if dock is None:
            return [user] if user else []
        return list(self.main.call(dock.my_names, WAIT_S, late=None) or ([user] if user else []))

    def allows(self, feature: str) -> bool:
        return bool(self.main.call(lambda: self._allows(feature), WAIT_S, late=False))

    def book(self) -> Any:
        dock = self.dock()
        return getattr(dock, "book", None) if dock is not None else None

    def run(self, label: str, work: Callable[[Any], Any], read: bool = False) -> Any:
        """work(book) through the dock's queue (its order: a save before the reads waiting), waited for."""
        dock = self.dock()
        if dock is None or getattr(dock, "book", None) is None:
            raise InputError("観測記録の保存先が未選択（MIKAGE の「観測記録」で選択）")
        done = threading.Event()
        box: dict[str, Any] = {}

        def kept(book) -> Any:
            box["value"] = work(book)
            return box["value"]

        def ended(message: Optional[str]) -> None:
            if message is not None:
                box["error"] = message
            done.set()

        def start() -> None:
            try:
                dock.do(label, kept, read=read, ended=ended)
            except Exception as error:  # noqa: BLE001 (the local store runs at once: its failure said)
                box["error"] = str(error) or type(error).__name__
                done.set()
            else:
                if getattr(dock, "book", None) is None:
                    box.setdefault("error", "観測記録の保存先が未選択")
                    done.set()

        self.main.later(start)
        if not done.wait(RUN_S):
            raise InputError(f"{label}: MIKAGE の処理待ちのまま（QGIS の観測記録で確認）")
        if "error" in box:
            raise InputError(f"{label}に失敗: {box['error']}")
        return box.get("value")

    def cut(self, found: Sequence[tuple], footprint: Optional[list], image_id: str,
            shows: Optional[Callable[[str, str], bool]] = None) -> tuple[list[AreaPart], float, tuple]:
        """As 画像の評価's window: cut by the footprint, the records in each and the 不可範囲 over each (of the image's read)."""
        book = self.book()
        points = [(o.lon, o.lat) for o in getattr(book, "records", ()) if o.image_id == image_id and o.deleted_at is None
                  and (shows is None or shows("TBL_OBSERVATION", o.level))]
        unseen = [([a.ring], a.unseen) for a in getattr(book, "areas", ()) if a.image_id == image_id and a.unseen and a.deleted_at is None
                  and (shows is None or shows("TBL_OBSERVATION_AREA", a.level))]
        choices = choices_of(found, footprint, points, unseen) if found and footprint else []
        share, reasons = whole_unseen(footprint, unseen) if footprint and unseen else (0.0, ())
        return ([AreaPart(c.area_id, c.name, c.rings, c.records, c.unseen, c.reasons) for c in choices], share, reasons)

    def plan_tools(self, ask: Any) -> Any:
        """
        撮像計画ファイル出力's surroundings as the dock has them (core/dash_inputs/plan_files.PlanTools): 撮像計画's
        satellites (its catalog as read there, outages attached), a GET with the sign-in (the cloud forecast), the
        outages and other names MIKAGE keeps, the schemas as the dock reads them, the dock's 出力先 and 地域の形に合わせる.
        """
        import json

        from ..core.jsonc import load_jsonc
        from ..core.dash_inputs.plan_files import PlanTools
        from ..core.esri import EsriError
        from ..core.named_areas import settings_for as named_area_settings
        from ..qgis_io import settings
        from ..qgis_io.network import get_bytes, post_file
        from ..qgis_io.prefs import requests as request_prefs
        from ..qgis_io.request_io import load_schema

        context, main, ports = self.context, self.main, self.ports

        def sats() -> list:
            port = ports.satellites() if ports is not None else None
            if port is None:
                return []
            done = threading.Event()
            box: dict[str, Any] = {}

            def then(found) -> None:
                box["sats"] = list(found)
                done.set()

            def failed(message) -> None:
                box["error"] = str(message)
                done.set()

            main.later(lambda: port.read(then, failed))
            if not done.wait(RUN_S):
                raise InputError("衛星カタログの取得待ちのまま（MIKAGE の「撮像計画」で確認）")
            if "error" in box:
                raise InputError(f"衛星カタログの取得に失敗: {box['error']}")
            return box["sats"]

        def follow(store) -> Optional[tuple]:
            areas = named_area_settings(context.config)
            if areas is None or store is None:
                return None
            key = f"{store.url}|{areas.areas.url}"
            return key, areas, None, main.call(lambda: request_prefs.area_follow_stamp(key), WAIT_S, late=(None, None))

        def followed(key: str, stamp: Any, now: float) -> None:
            main.later(lambda: request_prefs.set_area_follow_stamp(key, stamp, now))

        def outages_read(outages: list) -> None:
            main.later(lambda: context.set_outages(outages))

        def settings_json() -> Optional[dict]:
            # The settings file as read (Web ツール「日次の計算」's material carries its part the calculation reads).
            text = context.config_text
            try:
                value = load_jsonc(text) if text else None
            except ValueError:
                return None
            return value if isinstance(value, dict) else None

        def upload(url: str, name: str, data: bytes) -> dict:
            # The material to the web tool's uploads (as SAR シミュレーション's tiles), with MIKAGE's sign-in.
            answer = post_file(url, {"f": "json", "description": "MIKAGE 日次の計算の材料"}, "file", name, data, settings.auth_for(url))
            try:
                value = json.loads(answer.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                raise EsriError("材料の送信に対する応答は読み込み不可") from None
            if isinstance(value, dict) and isinstance(value.get("error"), dict):
                raise EsriError(f"{value['error'].get('code')} {value['error'].get('message') or ''}".strip())
            return value if isinstance(value, dict) else {}

        return PlanTools(sats, lambda url: get_bytes(url, settings.auth_for(url)), context.read_outages, context.satellite_names,
                         load_schema, lambda: main.call(request_prefs.request_export_folder, WAIT_S, late="") or "", follow, followed,
                         outages_read, settings_json, upload)

    def views(self) -> Any:
        return self.dash_views

    def listed(self, record: Any) -> Any:
        """A catalog's record as 観測記録 records on it without its file (ListedImage): the 結合画像 it is a scene of, joined by hand or by a 結合ルール."""
        from ..core.catalog.api import listed_image
        from ..core.esri import EsriError
        from ..qgis_io.image_joins_io import joined_image, keeper_of, units_of

        keeper = self.main.call(lambda: keeper_of(self.context), WAIT_S, late=None)
        if keeper is None:
            raise InputError("QGIS の応答待ちのまま（QGIS の画面を確認）")
        try:
            scenes = keeper.scenes_for(self.client(), record.catalog, [record])
        except EsriError as error:
            raise InputError(f"結合画像の表は取得不可: {error}") from None
        join, records = units_of(keeper, [record], scenes)[0]
        return joined_image(join, records) if join is not None else listed_image(record)

    def files_of_rows(self) -> Any:
        from ..qgis_io.row_files import RowFiles

        return RowFiles()

    def folder(self) -> str:
        from ..qgis_io import settings

        return self.main.call(settings.profile_folder, WAIT_S, late="")

    def finishing(self) -> tuple:
        """The dock's named areas of a review (`reviews.areaWhere`) and its reading of the teams' 二重確認."""
        dock = self.dock()
        if dock is None or dock.book is None:
            return None, None
        ownership = dock.ownership_part
        found = self.main.call(lambda: (ownership.review_areas_for(dock.book), ownership.double_check_reader(dock.book)), WAIT_S, late=None)
        if found is None:
            raise InputError("QGIS の応答待ちのまま（QGIS の画面を確認）")
        return found

    def changed(self, part: str, ids: Sequence[str]) -> None:
        reread, ports, ids = REREAD.get(part), self.ports, list(ids)
        if reread is not None and ports is not None:
            self.main.later(lambda: reread(ports, part, ids))

    def command(self, name: str, value: dict) -> dict:
        """「MIKAGE で開く」 and the like (COMMANDS), done on QGIS's main thread: {message}."""
        work = COMMANDS.get(name)
        if work is None:
            raise InputError(f"MIKAGE の操作が不明: {name}")
        return {"message": work(self, value)}


def _open_record(env: DashInputsWeb, value: dict) -> str:
    """{imageId, imageName, recordId?}: 観測記録 opens the image (when not open) and goes to the record."""
    dock = env.dock()
    if dock is None or getattr(dock, "book", None) is None:
        raise InputError("観測記録の保存先が未選択（MIKAGE の「観測記録」で選択）")
    image_id, name, record = value.get("imageId") or "", value.get("imageName") or "", value.get("recordId") or ""

    def on_record() -> None:
        o = dock.book.record(record) if record and dock.book is not None else None
        if o is not None:
            dock.go_to_record(o, quiet=True)

    def go() -> str:
        dock.open_image(image_id, name, None, then=on_record if record else None)
        dock.show()
        dock.raise_()
        bring_to_front(env.iface.mainWindow())
        return f"{name or image_id} を MIKAGE で表示"

    return env.main.call(go, WAIT_S, late="MIKAGE で表示中…")


def _copy(env: DashInputsWeb, value: dict) -> str:
    """通報's 「記録してコピー」: {text} onto the clipboard."""
    from qgis.PyQt.QtWidgets import QApplication

    text = value.get("text") or ""
    env.main.call(lambda: QApplication.clipboard().setText(text), WAIT_S, late=None)
    return "クリップボードへコピー"


def _mail(env: DashInputsWeb, value: dict) -> str:
    """通報's mail: {url} (mailto:) in the default mail program, as the 通知 dock's 「メールを作成」; InputError when it did not open."""
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtGui import QDesktopServices

    from ..core.dash_inputs.alert import PRACTICE
    from ..qgis_io import training_io

    if training_io.active() is not None:
        return PRACTICE  # (練習モード: nothing practised leaves the computer)
    url = value.get("url") or ""
    if not env.main.call(lambda: bool(QDesktopServices.openUrl(QUrl.fromEncoded(url.encode("ascii")))), WAIT_S, late=False):
        raise InputError("メールソフトの起動に失敗")
    return "メールソフトにメールを作成"


def _open_folder(env: DashInputsWeb, value: dict) -> str:
    """撮像計画ファイル出力's 「フォルダを開く」: {path} (a folder its files were written to) in the file manager."""
    from ..qgis_io.file_manager import show_folder

    path = value.get("path") or ""
    if not path or not env.main.call(lambda: show_folder(path), WAIT_S, late=True):
        raise InputError("フォルダの表示に失敗")
    return "フォルダを表示"


def _outages(env: DashInputsWeb, value: dict) -> str:
    """衛星の障害情報 written: {outages} (as read again) kept by MIKAGE (outagesChanged: 撮像計画, 撮像予定, the dialog)."""
    outages = list(value.get("outages") or [])
    env.main.later(lambda: env.context.set_outages(outages))
    return ""


#: What a part may ask MIKAGE to do in QGIS (InputEnv.command): name → fn(env, value) → message. One line each.
COMMANDS: dict[str, Callable[[DashInputsWeb, dict], str]] = {
    # 段 1
    "review": _open_record,

    # 段 2

    # 段 3
    "copy": _copy,
    "mail": _mail,
    "outages": _outages,

    # 追加の部品
    "open_folder": _open_folder,
}
