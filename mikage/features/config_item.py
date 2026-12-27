"""
設定ファイルのポータル配布 (`configItem`, core/config_item.py) on the screen: 「設定ファイル作成ツール…」 for the members of the
portal's group 「開発者グループ」 (tsudo 2026-12-27: 担当「管理者」 is joined by oneself, so not by it), and the messages
of a newer settings file: worked by as MIKAGE starts, waiting while MIKAGE runs (「今すぐ読み込み」).
"""
from __future__ import annotations

from qgis.core import Qgis
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QPushButton

from ..core import edition
from ..core.config_item import Version
from ..ui.docks import plain_tip, push_message
from .base import Feature, tr

ENTRY = "設定ファイル作成ツール…"


def described(version: Version) -> str:
    """「2027-01-12 09:30・衛星とモードの紐付けを追加」: when a version was published and what changed."""
    return "・".join(t for t in (version.when, version.memo.splitlines()[0] if version.memo else "") if t)


class ConfigItems(Feature):
    COMMANDS = ("open_config_builder",)

    def __init__(self, host):
        super().__init__(host)
        #: The message of a newer version, while it is on the bar.
        self._message = None

    def start(self) -> None:
        self.host.hidden_entries = self.host.hidden_entries | {tr(ENTRY)}
        item = self.context.item
        item.changed.connect(self._entry_state)
        item.updated.connect(self._updated)
        item.newer.connect(self._newer)
        item.refused.connect(self._refused)

    def add_actions(self) -> None:
        self.entry("config_builder", ENTRY, "open_config_builder")

    def _entry_state(self) -> None:
        """The entry for those who may publish only (who they are is read from the portal as MIKAGE starts)."""
        shown = self.context.item.is_developer() and not edition.training_only()
        hidden = self.host.hidden_entries
        wanted = hidden - {tr(ENTRY)} if shown else hidden | {tr(ENTRY)}
        if wanted != hidden:
            self.host.hidden_entries = wanted
            self.host.apply_roles()

    def open_config_builder(self) -> None:
        """設定ファイル作成ツール in the browser, with the portal's settings file and 「公開…」."""
        web = self.ports.analysis_web()
        try:
            if web is not None:
                web.open_builder()
        except OSError as error:
            self.iface.messageBar().pushMessage(tr("設定ファイル作成ツール"), tr("読み込みに失敗: {0}").format(error), Qgis.MessageLevel.Warning, 8)

    # ---- the messages ------------------------------------------------------------------------------------

    def _take_off(self) -> None:
        message, self._message = self._message, None
        if message is not None and not sip.isdeleted(message):
            self.iface.messageBar().popWidget(message)

    def _updated(self, version: Version) -> None:
        self._take_off()
        self.iface.messageBar().pushMessage(tr("設定ファイル"), plain_tip(tr("新しい版に更新（{v}）").format(v=described(version))),
                                            Qgis.MessageLevel.Info, 10)

    def _newer(self, version: Version) -> None:
        self._take_off()
        bar = self.iface.messageBar()
        item = bar.createMessage(tr("設定ファイル"), plain_tip(tr("新しい版あり（{v}）。次の起動で反映").format(v=described(version))))
        button = QPushButton(tr("今すぐ読み込み"), item)
        button.setToolTip(tr("設定ファイルを読み直す（入力中の内容と一覧は消える）"))
        button.clicked.connect(lambda _on=False: self._read_now())
        item.layout().addWidget(button)
        self._message = item
        push_message(bar, item, Qgis.MessageLevel.Info, 0)

    def _read_now(self) -> None:
        self._take_off()
        self.context.item.reload_now()

    def _refused(self, why: str) -> None:
        self.iface.messageBar().pushMessage(tr("設定ファイル"), plain_tip(tr("{why}。前の版で動作中").format(why=why)), Qgis.MessageLevel.Warning, 0)

    def unload(self) -> None:
        self._take_off()
