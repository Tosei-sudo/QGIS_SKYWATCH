"""The plugin's settings: the settings file, who records, the authentication of each service, and what was wrong in the file."""
from __future__ import annotations

from typing import Callable, Optional

from qgis.gui import QgsAuthConfigSelect
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import sign_in
from ..core.local_copy import COG
from ..core.obs.api import place_cache
from ..qgis_io import fast_draw, lagrange, local_copy_io, overviews_io, raster_speed, settings
from ..qgis_io.prefs import images as image_prefs
from ..qgis_io.prefs import maps as map_prefs
from ..qgis_io.context import PluginContext
from ..qgis_io.users_io import recorder_keeper_of
from . import last_inputs
from .docks import name_cancel, plain_tip
from .fit import fit_text


class SettingsDialog(QDialog):
    def __init__(self, context: PluginContext, parent: QWidget | None = None, may_change_source: bool = True,
                 raster_speed: Optional[Callable] = None, admin_rows: bool = True):
        """
        `may_change_source`: the roles in use have 「設定ファイルの切り替え」 (管理者,
        core/roles.py); without it the settings file can be chosen only while none is.
        `admin_rows`: the settings file on 基本, the connections and the settings file's problems on 「接続」 (担当「管理者」
        and no role); else all three on the last tab 「管理者向け」 (tsudo 2026-11-28, 点検 6).
        `raster_speed(parent)`: opens 「地図の描画の速さ」 (plugin.open_raster_speed) for 「地図の描画」's 「詳しく…」.
        """
        super().__init__(parent)
        fit_text(self)
        self.context = context
        self.setWindowTitle(self.tr("MIKAGE の設定"))
        self.resize(760, 560)

        self.source = QLineEdit(settings.config_source())
        shipped = settings.bundled_config()
        self.source.setPlaceholderText(self.tr("空欄なら同梱の config.json を使用") if shipped
                                       else self.tr("config.json のパスか URL（https://…/config.json）"))
        if shipped:
            self.source.setToolTip(self.tr("同梱の設定ファイル: {path}。ここに指定するとそちらを優先").format(path=shipped))
        browse = QPushButton(self.tr("参照"))
        browse.clicked.connect(self._browse)
        load = QPushButton(self.tr("読み込み"))
        load.clicked.connect(self._load)
        #: The zip locks the plugin to its shipped settings file: no other can be chosen.
        self.locked = settings.config_locked()
        if self.locked:
            self.source.setText(shipped)
            self.source.setReadOnly(True)
            self.source.setToolTip(self.tr("同梱の設定ファイルに固定（他の設定ファイルは指定不可）: {path}").format(path=shipped))
            browse.setEnabled(False)
            load.setToolTip(self.tr("同梱の設定ファイルを再読み込み"))
        elif not may_change_source and (settings.config_source() or shipped):
            self.locked = True
            self.source.setText(settings.config_source() or shipped)
            self.source.setReadOnly(True)
            self.source.setToolTip(self.tr("設定ファイルの切り替えは担当「管理者」の機能（メニュー「担当と個人設定…」）"))
            browse.setEnabled(False)
            load.setToolTip(self.tr("現在の設定ファイルを再読み込み"))
        buttons_row = QHBoxLayout()
        buttons_row.addWidget(browse)
        buttons_row.addWidget(load)

        self.recorder = QLineEdit(settings.recorder_shown())
        self.recorder.setPlaceholderText(self.tr("空欄なら Windows のユーザー名"))
        self.recorder.setToolTip(self.tr("観測記録に付ける名前。既定は Windows のユーザー名"))

        # Tabs 基本・控えと消去・接続 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録). Each a grid, not a form: a
        # form row of a wrapped text and a button was given one line's height where the text needed two (drawn over
        # the next row; found 2026-11-15 in a real QGIS).
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        kept = QGridLayout()
        kept.setColumnStretch(1, 1)
        # 設定ファイル: the first row for the administrators, else in 「管理者向け」 (below).
        source_grid = form if admin_rows else QGridLayout()
        source_grid.setColumnStretch(1, 1)
        source_grid.addWidget(QLabel(self.tr("設定ファイル")), 0, 0)
        source_grid.addWidget(self.source, 0, 1)
        source_grid.addLayout(buttons_row, 0, 2)
        form.addWidget(QLabel(self.tr("記録者")), 1, 0)
        form.addWidget(self.recorder, 1, 1, 1, 2)
        self.startup_layers = QCheckBox(self.tr("起動時と新規プロジェクトで、組織で決めたレイヤーを追加"))
        self.startup_layers.setChecked(map_prefs.startup_layers_on())
        form.addWidget(self.startup_layers, 2, 1, 1, 2)
        self.cache = QLabel()
        self.cache.setWordWrap(True)
        self.clear_cache = QPushButton(self.tr("縮小版を消去"))
        self.clear_cache.setToolTip(self.tr("書き込み不可のフォルダの画像用に作成した縮小版（表示を速くする控え）を消去。使用中の場合があるため、次に QGIS を起動したときに消去"))
        self.clear_cache.clicked.connect(self._clear_cache)
        kept.addWidget(QLabel(self.tr("画像の縮小版")), 0, 0)
        kept.addWidget(self.cache, 0, 1)
        kept.addWidget(self.clear_cache, 0, 2)
        self._show_cache()
        self.places = QLabel()
        self.places.setWordWrap(True)
        self.clear_places = QPushButton(self.tr("控えを消去"))
        self.clear_places.setToolTip(self.tr("通報・書き出し・式の関数で使用した地名と国の形の控えを消去（次の使用時に再取得）"))
        self.clear_places.clicked.connect(self._clear_places)
        kept.addWidget(QLabel(self.tr("地名・国の控え")), 1, 0)
        kept.addWidget(self.places, 1, 1)
        kept.addWidget(self.clear_places, 1, 2)
        self._show_places()
        self.last_inputs = QLabel(self.tr("前回の入力を次の入力の初期値に使用（このユーザープロファイルに保存）"))
        self.last_inputs.setWordWrap(True)
        self.forget_inputs = QPushButton(self.tr("記憶した値を消去"))
        self.forget_inputs.setToolTip(self.tr("撮像依頼・撮像計画の衛星と条件・観測記録の種別などで記憶した前回の入力を消去し、各フォームの既定値に戻す"))
        self.forget_inputs.clicked.connect(self._forget_inputs)
        kept.addWidget(QLabel(self.tr("入力の初期値")), 2, 0)
        kept.addWidget(self.last_inputs, 2, 1)
        kept.addWidget(self.forget_inputs, 2, 2)
        # 地図の描画を速くする設定 (qgis_io/raster_speed.py): what is in use, the details and turning it off in its own window.
        self.raster = QLabel()
        self.raster.setWordWrap(True)
        self.raster_more = QPushButton(self.tr("詳細…"))
        self.raster_more.setToolTip(self.tr("描画を速くする設定の確認と切り替え"))
        self._open_raster = raster_speed
        self.raster_more.clicked.connect(self._raster_details)
        self.raster_more.setEnabled(raster_speed is not None)
        form.addWidget(QLabel(self.tr("地図の描画")), 6, 0)
        form.addWidget(self.raster, 6, 1)
        form.addWidget(self.raster_more, 6, 2)
        self._show_raster()
        # 手元にコピーして見る (`localCopy`, qgis_io/local_copy_io.py): where the copies are, how many, and room made.
        self.copies = QLabel()
        self.copies.setWordWrap(True)
        self.clear_copies = QPushButton(self.tr("未使用のコピーを消去"))
        self.clear_copies.setToolTip(self.tr("共有フォルダの大きな画像を手元にコピーしたもの・描画の遅い画像を COG に変換したもののうち、"
                                             "開いていないものを消去（次に開くとき、再度コピー・変換）"))
        self.clear_copies.clicked.connect(self._clear_copies)
        kept.addWidget(QLabel(self.tr("手元のコピー")), 3, 0)
        kept.addWidget(self.copies, 3, 1)
        kept.addWidget(self.clear_copies, 3, 2)
        self._show_copies()
        # Moved here from 画像カタログ (tsudo, 2026-11-19: its button became 「フォルダを開く」).
        self.folders = QLabel()
        self.folders.setWordWrap(True)
        self.clear_folders = QPushButton(self.tr("対応を消去"))
        self.clear_folders.setToolTip(self.tr("画像のフォルダの読み替えで、この PC で選択したフォルダの記憶を消去（次に画像を開くとき、フォルダを再選択）"))
        self.clear_folders.clicked.connect(self._clear_folders)
        kept.addWidget(QLabel(self.tr("画像のフォルダの対応")), 4, 0)
        kept.addWidget(self.folders, 4, 1)
        kept.addWidget(self.clear_folders, 4, 2)
        self._show_folders()
        # 設定ファイルの signIn (qgis_io/sign_in_io.py): each portal's way of signing in, and who is signed in.
        self.sign_in = QLabel()
        self.sign_in.setWordWrap(True)
        self.sign_in.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sign_in_again = QPushButton(self.tr("再確認"))
        self.sign_in_again.setToolTip(self.tr("統合 Windows 認証のポータルへのサインインを再確認"))
        self.sign_in_again.clicked.connect(self._check_sign_in)
        form.addWidget(QLabel(self.tr("サインイン")), 9, 0)
        form.addWidget(self.sign_in, 9, 1)
        form.addWidget(self.sign_in_again, 9, 2)
        context.sign_in.changed.connect(self._show_sign_in)
        self._show_sign_in()

        self.services = QTableWidget(0, 4)
        self.services.setHorizontalHeaderLabels([self.tr("用途"), self.tr("名前"), self.tr("URL"), self.tr("認証設定")])
        self.services.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.services.verticalHeader().setVisible(False)
        self.problems = QListWidget()
        self.status = QLabel()
        self.status.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)
        for grid, name in ((form, self.tr("基本")), (kept, self.tr("控えと消去"))):
            page = QWidget()
            v = QVBoxLayout(page)
            v.setContentsMargins(0, 8, 0, 0)
            v.addLayout(grid)
            v.addStretch(1)
            self.tabs.addTab(page, name)
        admin_page = QWidget()
        admin = QVBoxLayout(admin_page)
        admin.setContentsMargins(0, 8, 0, 0)
        if not admin_rows:
            admin.addLayout(source_grid)
        admin.addWidget(QLabel(self.tr("接続の認証（設定ファイルの signIn にないサーバーは、QGIS の認証設定を選択可能）")))
        admin.addWidget(self.services, 2)
        admin.addWidget(QLabel(self.tr("設定ファイルの問題")))
        admin.addWidget(self.problems, 1)
        #: The tab of the connections and the problems: 「接続」, or for the roles without 管理者 「管理者向け」, with the
        #: settings file too (tsudo 2026-11-28, 点検 6: they are not for every day).
        self.admin_name = self.tr("接続") if admin_rows else self.tr("管理者向け")
        self.admin_tab = self.tabs.addTab(admin_page, self.admin_name)
        if not admin_rows:
            self.tabs.setTabToolTip(self.admin_tab, self.tr("設定ファイル・接続の認証・設定ファイルの問題（通常は使用しない。管理者の指示があったときに使用）"))
        layout.addWidget(self.status)
        layout.addWidget(buttons)

        self._selects: dict[str, QgsAuthConfigSelect] = {}
        context.configChanged.connect(self._fill)
        context.item.changed.connect(self._show_status)
        self._fill()

    def done(self, result: int) -> None:
        """Closed: no longer fills itself again on each reading of the settings (#87)."""
        for signal, slot in ((self.context.configChanged, self._fill), (self.context.sign_in.changed, self._show_sign_in),
                             (self.context.item.changed, self._show_status)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        super().done(result)

    def _show_sign_in(self) -> None:
        lines = self.context.sign_in.lines()
        self.sign_in.setText("\n".join(lines) if lines else self.tr("組織のサインインの設定なし（サーバーごとに接続の表で QGIS の認証設定を選択）"))
        self.sign_in_again.setEnabled(any(r.method == "iwa" for r in sign_in.rules()))

    def _check_sign_in(self) -> None:
        tokens = sign_in.tokens()
        if tokens is not None:
            tokens.forget()
        if not self.context.sign_in.check():
            self._show_sign_in()

    def _show_raster(self) -> None:
        """In use or not, in plain words (GDAL's threads and cache are in 「詳しく…」 and the log: raster_speed.summary)."""
        zoom = self.tr("、") + self.tr(lagrange.shown())
        if raster_speed.personal_off():
            self.raster.setText(self.tr("使用しない（「詳細…」で切り替え）") + zoom)
            return
        text = self.tr("描画を速くする設定を使用中（QGIS の設定の変更 {n} 件。内容は「詳細…」）").format(n=len(raster_speed.qgis_changed()))
        self.raster.setText(text + (self.tr("、MIKAGE の高速描画") if fast_draw.on() else "") + zoom)

    def _raster_details(self) -> None:
        if self._open_raster is not None:
            self._open_raster(self)
            self._show_raster()

    def _show_cache(self) -> None:
        folder = overviews_io.cache_folder()
        # overviews.location "temp": the .ovr are in this QGIS's temporary folder (the cache keeps only their .aux.xml).
        temp = ""
        options = overviews_io.current
        if options.enabled and options.location == "temp":
            n, size = overviews_io.temp_size(options)
            temp = self.tr("一時フォルダ {folder}（{n} 件、{mb:.1f} MB。QGIS を閉じると消去）").format(
                folder=overviews_io.temp_folder(options, make=False), n=n, mb=size / 1048576)
        if not folder:
            text = self.tr("なし（書き込み不可のフォルダの画像には縮小版を作成しない）")
            self.cache.setText(temp + "\n" + text if temp else text)
            self.clear_cache.setEnabled(False)
            return
        n, size = overviews_io.cache_size(folder)
        text = self.tr("{folder}（{n} 件、{mb:.1f} MB）").format(folder=folder, n=n, mb=size / 1048576)
        if image_prefs.overview_cache_to_clear():
            text += self.tr("。次回起動時に消去")
        self.cache.setText(temp + "\n" + self.tr("控え ") + text if temp else text)
        self.clear_cache.setEnabled(n > 0 and not image_prefs.overview_cache_to_clear())

    def _show_copies(self) -> None:
        options = local_copy_io.current
        if not options.enabled:
            self.copies.setText(self.tr("使用しない（組織の設定）"))
            self.clear_copies.setEnabled(False)
            return
        folder = local_copy_io.base_folder(options)
        found = local_copy_io.copies(folder)
        n, size = len(found), sum(c.bytes for c in found)
        # 裏で COG に変換 (`localCopy.cog`, qgis_io/cog_io.py): the COGs are kept with the copies.
        cogs = sum(1 for c in found if c.kind == COG)
        when = self.tr("QGIS を閉じると消去") if options.location == "temp" else self.tr("次回も使う")
        self.copies.setText(self.tr("{folder}（{n} 件{cogs}、{gb:.1f} GB。上限 {top:g} GB、{when}）").format(
            folder=folder, n=n, cogs=self.tr("、うち COG {c} 件").format(c=cogs) if cogs else "", gb=size / 1024 ** 3,
            top=options.max_gb, when=when))
        self.clear_copies.setEnabled(n > 0)

    def _clear_copies(self) -> None:
        local_copy_io.clear_unused()
        self._show_copies()

    def _clear_cache(self) -> None:
        overviews_io.clear_cache_next_start()
        self._show_cache()

    def _show_folders(self) -> None:
        folders = image_prefs.path_folders()
        if not folders:
            self.folders.setText(self.tr("なし（共有フォルダの画像を開くときに選択したフォルダをここに表示）"))
        else:
            pairs = [f"{prefix} → {folder}" for prefix, folder in sorted(folders.items())]
            self.folders.setText("、".join(pairs[:3]) + (self.tr(" 他 {n} 件").format(n=len(pairs) - 3) if len(pairs) > 3 else ""))
        self.clear_folders.setEnabled(bool(folders))

    def _clear_folders(self) -> None:
        image_prefs.clear_path_folders()
        self._show_folders()

    def _show_places(self) -> None:
        squares, shapes, size = place_cache.PLACES.info()
        self.places.setText(self.tr("1 度四方 {s} マス、ポリゴン {n} 件、{mb:.1f} MB（使用した場所のみ。上限 {top} MB、古いものから消去）").format(
            s=squares, n=shapes, mb=size / 1048576, top=place_cache.DISK_BYTES // 1048576))
        self.clear_places.setEnabled(squares > 0 or shapes > 0)

    def _clear_places(self) -> None:
        place_cache.PLACES.clear()
        self._show_places()

    def _forget_inputs(self) -> None:
        last_inputs.forget_all()
        self.last_inputs.setText(self.tr("消去済み。次に開くフォームから既定値（開いているフォームは現在の値のまま）"))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("設定ファイルの選択"), self.source.text(), self.tr("設定ファイル (*.json *.jsonc);;すべてのファイル (*)"))
        if path:
            self.source.setText(path)
            self._load()

    def _load(self) -> None:
        self._keep_auth()
        if not self.locked:
            settings.set_config_source(self.source.text())
        self.status.setText(self.tr("読み込み中…"))
        # The settings the portal keeps (`configItem`): asked for a newer version first.
        if not self.context.item.check(reload=True):
            self.context.reload()

    def _keep_auth(self) -> None:
        mapping = settings.auth_map()
        for url, select in self._selects.items():
            mapping[url] = select.configId()
        settings.set_auth_map(mapping)

    def _fill(self) -> None:
        mapping = settings.auth_map()
        services = self.context.services()
        self._selects = {}
        self.services.setRowCount(len(services))
        for i, s in enumerate(services):
            for j, text in enumerate((s.role, s.label, s.url)):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.services.setItem(i, j, item)
            rule = sign_in.rule_for(s.url) if s.url.lower().startswith(("http://", "https://")) else None
            if rule is not None:
                # The settings file says how this server is signed in to: nothing to choose here.
                item = QTableWidgetItem(self.tr("設定ファイル（{how}）").format(how=sign_in.METHODS[rule.method]))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip(plain_tip(self.tr("signIn の「{label}」").format(label=rule.label)))
                self.services.setItem(i, 3, item)
                self.services.removeCellWidget(i, 3)
                continue
            self.services.takeItem(i, 3)
            select = QgsAuthConfigSelect(self.services)
            select.setConfigId(mapping.get(s.url, ""))
            self.services.setCellWidget(i, 3, select)
            self._selects[s.url] = select
        # The 認証設定 column as wide as its choice and buttons (narrower, they were drawn over one another).
        self.services.resizeColumnToContents(0)
        if self._selects:
            self.services.setColumnWidth(3, max(s.sizeHint().width() for s in self._selects.values()))
        self.services.resizeRowsToContents()
        self.problems.clear()
        self.problems.addItems(self.context.problems)
        # The message bar's 「問題 n 件」 opens this to show them: their tab says so, in front.
        n = len(self.context.problems)
        self.tabs.setTabText(self.admin_tab, self.tr("{t}（問題 {n}）").format(t=self.admin_name, n=n) if n else self.admin_name)
        if n:
            self.tabs.setCurrentIndex(self.admin_tab)
        self._show_status()

    def _show_status(self) -> None:
        """Which settings file MIKAGE works by, how many problems it has; the portal's version (`configItem`) under it."""
        services = self.context.services()
        if not self.context.source:
            text = self.tr("設定ファイルなし（サンプルの衛星とローカル保存で動作）")
        elif self.context.locked and not self.context.problems:
            text = self.tr("同梱の設定ファイルに固定。問題なし（接続 {n} 件）").format(n=len(services))
        elif self.context.bundled and not self.context.problems:
            text = self.tr("同梱の設定ファイルを使用。問題なし（接続 {n} 件）").format(n=len(services))
        elif self.context.problems:
            text = self.tr("問題 {n} 件").format(n=len(self.context.problems))
        else:
            text = self.tr("問題なし（接続 {n} 件）").format(n=len(services))
        item = self.context.item
        if item.copy is not None:
            # (What is shipped or chosen only says where the portal's is.)
            n = len(self.context.problems)
            text = (self.tr("問題 {n} 件") if n else self.tr("問題なし（接続 {n} 件）")).format(n=n or len(services))
        self.status.setText("\n".join(t for t in (item.text(), text) if t))

    def accept(self) -> None:
        self._keep_auth()
        recorder_keeper_of(self.context).choose(self.recorder.text())
        map_prefs.set_startup_layers_on(self.startup_layers.isChecked())
        if not self.locked and self.source.text().strip() != settings.config_source():
            settings.set_config_source(self.source.text())
            self.context.reload()
        super().accept()
