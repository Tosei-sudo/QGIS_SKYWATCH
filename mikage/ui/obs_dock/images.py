"""
観測記録ドックの画像 (ui/obs_dock, docs/architecture.md 段階7): the images recorded on: their list, the one chosen,
its time and satellite, the footprints and layers. A part of the dock (part.py).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional, Sequence

from qgis.core import QgsLayerTree, QgsMapLayerType, QgsProject, QgsRasterLayer, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

try:  # Qt6
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QAction

from ...core.obs.api import FormValues, ObservationBook, ObservedImage, read_quantity
from ...core.obs.api import SATELLITE_ORIGINS
from ...core.util import read_number
from ...qgis_io.geometry import WGS84, from_wgs84, view_box
from ...qgis_io.map_view_io import fitted_boxes
from ...qgis_io import image_group, layer_changes, shift_io
from ...qgis_io.image_order import bring_up
from ...qgis_io.listed_layers import listed_image_of
from ...qgis_io.obs_images import (
    SatelliteLookup, can_mark, image_layers, is_image_layer, open_images, set_manual_time, set_record_on, set_typed_satellite,
)
from ...qgis_io.tasks import run_task
from ..docks import plain_tip
from .common import _ms_of, button, completer
from ..elided_combo import ElidedCombo
from ..emphasis import LIGHT, emphasize
from ..list_views import MenuToolButton
from ..time_edit import ZoneTimeEdit
from .part import Part


class ImagesPart(Part):
    """観測記録ドックの画像."""

    def __init__(self, dock):
        super().__init__(dock)
        self._shown: Optional[dict[str, bool]] = None
        self._following = False
        #: The images as last drawn (images_drawn), and whether a layer was chosen while layers changed together (obs_dock/images.py).
        self.drawn_images: Optional[tuple] = None
        self._chosen_while_held = False
        #: The settings the satellite names were asked for (_read_satellite_choices).
        self._satellites_asked = None
        # An image lined up anew (位置ずらし・クイック幾何補正): the pixels of the records carried into it follow (follow_lineups).
        self._lineup_layers: set[str] = set()
        self._lineup_seen: dict[int, set[str]] = {}
        self.lineup_timer = QTimer(self.dock)
        self.lineup_timer.setSingleShot(True)
        self.lineup_timer.timeout.connect(self.follow_lineups)

    # ---- building

    def build_image_row(self, b: QVBoxLayout) -> None:
        """◀ the image ▶ and 「画像 ▾」."""
        tr = self.tr
        # The image: ◀ ▶ through them, and what is done less often with it under 「画像 ▾」 (tsudo 2026-12-01: the buttons
        # grew with what can be recorded; spread over tabs and menus, the screen stays plain).
        row = QHBoxLayout()
        self.prev_button = button("◀", tr("前の画像（撮像日時の順、PageUp）"), lambda: self.step(-1))
        # As wide as the dock lets it be, a long image ID shortened in the middle (tsudo 2026-11-25), whole in the list.
        # At least 16 characters: with 24 the row was wider than the dock at its usual width (440 px), which scrolled sideways.
        self.image_select = ElidedCombo(16)
        self.image_select.setToolTip(tr("画像"))
        self.image_select.activated.connect(self._image_chosen)
        self.next_button = button("▶", tr("次の画像（撮像日時の順、PageDown）"), lambda: self.step(1))
        # The much used (ui/emphasis.py): going through the images, both ways.
        emphasize(self.prev_button, LIGHT)
        emphasize(self.next_button, LIGHT)
        # ◀ ▶ as narrow as their marks: the room is the image's (Qt's buttons are at least 80 pixels wide).
        for w in (self.prev_button, self.next_button):
            w.setFixedWidth(max(32, w.fontMetrics().horizontalAdvance(w.text()) + 20))
        self._build_image_menu()
        for w in (self.prev_button, self.image_select, self.next_button, self.image_menu_button):
            row.addWidget(w)
        row.setStretchFactor(self.image_select, 1)
        b.addLayout(row)

    def _build_image_menu(self) -> None:
        """「画像 ▾」."""
        tr = self.tr
        self.image_menu_button = MenuToolButton()
        self.image_menu_button.setText(tr("画像"))
        self.image_menu_button.setToolTip(tr("ファイルのない画像の追加・イベントに追加・地図の表示"))
        self.image_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.image_menu = QMenu(self.image_menu_button)
        self.image_menu.setToolTipsVisible(True)
        self.image_menu_button.setMenu(self.image_menu)
        self.list_button = self.image_menu.addAction(tr("ファイルのない画像を一覧に追加…"))
        self.list_button.setToolTip(tr("ファイルのない画像を一覧に追加（画像 ID と撮像日時で指定）"))
        self.list_button.setCheckable(True)
        self.list_button.toggled.connect(self._toggle_list_form)
        self.image_event_button = self.image_menu.addAction(tr("この画像をイベントに追加…"))
        self.image_event_button.setToolTip(tr("この画像を対応中のイベント（地震対応など）に追加"))
        self.image_event_button.triggered.connect(lambda _on=False: self.dock.outputs_part.add_image_to_event())
        self.image_event_button.setVisible(False)
        self.image_menu.addSeparator()
        self.dock.overlay_part.build_menu(self.image_menu)

    def build_list_form(self, b: QVBoxLayout) -> None:
        """An image without its file."""
        tr = self.tr
        self.list_form = QGroupBox(tr("ファイルなしの画像"))
        f = QFormLayout(self.list_form)
        self.list_id = QLineEdit()
        self.list_id.setPlaceholderText(tr("例: 外部システムの画像番号"))
        self.recorded_model = completer(self.dock, self.list_id)
        self.list_name = QLineEdit()
        self.list_name.setPlaceholderText(tr("空欄で画像 ID"))
        # Times in the person's zone (日本時間・UTC, ui/time_edit.py).
        self.list_time = ZoneTimeEdit()
        self.list_time.setCalendarPopup(True)
        self.list_time_known = QCheckBox(tr("撮像日時あり"))
        self.list_box = QCheckBox(tr("範囲: 地図の表示範囲"))
        self.list_box.setToolTip(tr("継続候補（白抜きの印）を地図の表示範囲内に限定"))
        f.addRow(tr("画像 ID"), self.list_id)
        f.addRow(tr("名前"), self.list_name)
        times = QHBoxLayout()
        times.addWidget(self.list_time_known)
        times.addWidget(self.list_time, 1)
        f.addRow(tr("撮像日時"), times)
        f.addRow(self.list_box)
        note = QLabel(tr("ファイルなしで、背景地図や他の画像の上に記録。地図の枠のレイヤーを削除すると、一覧から除外（記録は残る）"))
        note.setWordWrap(True)
        f.addRow(note)
        actions = QHBoxLayout()
        actions.addWidget(button(tr("追加"), "", self._list_from_form))
        self.unlist_button = button(tr("一覧から除外"), tr("この画像を一覧から除外（記録は残る）"),
                                    self.unlist)
        actions.addWidget(self.unlist_button)
        actions.addWidget(button(tr("取消"), "", lambda: self.list_button.setChecked(False)))
        f.addRow(actions)
        self.list_id.returnPressed.connect(self._list_from_form)
        self.list_form.hide()
        b.addWidget(self.list_form)

    def build_missing_rows(self, b: QVBoxLayout) -> None:
        """The time and the satellite of an image that does not say them."""
        tr = self.tr
        # The time of an image that does not say.
        self.time_row = QWidget()
        t = QHBoxLayout(self.time_row)
        t.setContentsMargins(0, 0, 0, 0)
        t.addWidget(QLabel(tr("撮像日時なし")))
        self.time_input = ZoneTimeEdit()
        self.time_input.setCalendarPopup(True)
        t.addWidget(self.time_input, 1)
        t.addWidget(button(tr("入力"), "", self.set_image_time))
        self.time_row.hide()
        b.addWidget(self.time_row)

        # 衛星名 of an image that does not say (tsudo 2026-11-20: images outside the catalog).
        self.satellite_row = QWidget()
        t = QHBoxLayout(self.satellite_row)
        t.setContentsMargins(0, 0, 0, 0)
        t.addWidget(QLabel(tr("衛星名なし")))
        self.satellite_input = QComboBox()
        self.satellite_input.setEditable(True)
        self.satellite_input.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.satellite_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.satellite_input.setToolTip(tr("この画像を撮像した衛星（センサー）を選択または入力。"
                                           "衛星名が空の、この画像の記録と不可範囲にも入力"))
        self.satellite_input.lineEdit().setPlaceholderText(tr("例: WV03"))
        self.satellite_input.lineEdit().returnPressed.connect(self.set_image_satellite)
        t.addWidget(self.satellite_input, 1)
        t.addWidget(button(tr("入力"), "", self.set_image_satellite))
        self.satellite_row.hide()
        b.addWidget(self.satellite_row)

    def refresh_images(self, changed_only: bool = False) -> None:
        """
        The project's images again. `changed_only` (the project's layers
        changed): the dock is drawn again only when its images did (another
        layer added, as an AI result's, left the list as it was: about 70 ms
        of a stopped screen with 300 records around, 2026-12-15).
        """
        dock = self.dock
        if dock.book is None:
            return
        active = dock.iface.activeLayer()
        images = open_images(satellites=self._satellite_lookup())
        was = dock.book.current
        dock.book.set_open_images(images, active.id() if isinstance(active, QgsRasterLayer) else None)
        if not changed_only or self.images_drawn() != self.drawn_images:
            dock.view_part.render()
        if was is not None and (dock.book.current is None or dock.book.current.id != was.id):
            # The image recorded on closed with one's 担当 with records open on it: asked closed (tsudo 2026-12-05).
            dock.ownership_part.image_left(was)
        if any(not i.satellite or i.satellite_origin == "metadata" for i in images):
            # Names to look for in file names and to spell by: read once they are needed (an image outside the catalog).
            self._read_satellite_choices()

    def _satellite_lookup(self) -> SatelliteLookup:
        """What finding the images' 衛星名 needs: the names read so far and the catalogs."""
        return SatelliteLookup(self.dock.context.known_satellite_choices(), tuple(self.dock.context.config.image_catalogs))

    def _read_satellite_choices(self) -> None:
        """
        The satellite names (the image catalogs' sensors, the satellite
        catalogs' names, the alias table) read in the background, once per
        settings file: then the images' 衛星名 are looked for again (file names,
        spelling) and offered in 「衛星不明（入力）」.
        """
        dock = self.dock
        c = dock.context.config
        if self._satellites_asked is c or dock.context.satellite_choices_read():
            return
        # Once per settings file (one that could not be read whole is not asked again on every change of layers).
        self._satellites_asked = c
        if not (any(x.fields.get("sensor") for x in c.image_catalogs) or c.satellite_catalogs or c.satellite_aliases):
            return
        config = c

        def done(choices) -> None:
            if dock.context.config is not config:
                return
            self.fill_satellite_input()
            if choices:
                self.refresh_images()

        run_task(self.tr("衛星名の候補の取得"), lambda task: dock.context.satellite_choices(cancelled=task.isCanceled), done,
                 lambda _message: None)

    def fill_satellite_input(self) -> None:
        """The names offered in 「衛星不明（入力）」 (what is typed there is kept)."""
        typed = self.satellite_input.currentText()
        self.satellite_input.blockSignals(True)
        self.satellite_input.clear()
        self.satellite_input.addItems(self.dock.context.known_satellite_choices().offered())
        self.satellite_input.setCurrentIndex(-1)
        self.satellite_input.setEditText(typed)
        self.satellite_input.blockSignals(False)

    def image_tip(self, image: Optional[ObservedImage]) -> str:
        """The image chooser's tip: the image, and its 衛星名 with where it came from."""
        if image is None:
            return self.tr("画像")
        # A joined image (結合画像): its scenes, the first its id.
        scenes = self.tr("\n結合画像のシーン: {s}").format(s="・".join(image.scenes)) if len(image.scenes) > 1 else ""
        if not image.satellite:
            return self.tr("画像: {n}\n衛星名: 不明").format(n=image.name) + scenes
        origin = SATELLITE_ORIGINS.get(image.satellite_origin, "")
        return self.tr("画像: {n}\n衛星名: {s}").format(n=image.name, s=image.satellite) + (f"（{origin}）" if origin else "") + scenes

    def images_drawn(self) -> Optional[tuple]:
        """What the dock shows of the images (kept by render; refresh_images(changed_only) draws again when it differs)."""
        book = self.dock.book
        return (id(book), [replace(e) for e in book.images], book.current) if book is not None else None

    def layers_changed(self, *_args) -> None:
        # Layers added and removed together (an image opened, the one before closed): the images read again once, at the end.
        if not layer_changes.later(("observations", id(self.dock)), self._layers_settled):
            self.refresh_images(changed_only=True)

    def _layers_settled(self) -> None:
        """After layers changed together (qgis_io/layer_changes.py): the images again, then the layer chosen meanwhile followed."""
        if sip.isdeleted(self.dock):
            return
        chosen, self._chosen_while_held = self._chosen_while_held, False
        self.refresh_images(changed_only=True)
        if chosen:
            self.layer_chosen(self.dock.iface.activeLayer())

    # ---- an image lined up anew: the pixels of the records carried into it ----

    def image_lined_up(self, layer_id: str) -> None:
        """A layer moved (位置ずらし, クイック幾何補正, or either taken back): its image's carried records follow, soon (follow_lineups)."""
        self._lineup_layers.add(layer_id)
        self.lineup_timer.start(0)

    def lineups_later(self) -> None:
        """follow_lineups soon, when an image was lined up or one is not looked at yet (cheap: called on every render)."""
        book = self.dock.book
        if book is None or not book.loaded or self.lineup_timer.isActive():
            return
        seen = self._lineup_seen.get(id(book), set())
        if self._lineup_layers or any(i.id not in seen and i.layer_ids and not book.needs_around(i.id) for i in book.images):
            self.lineup_timer.start(0)

    def follow_lineups(self) -> None:
        """
        The records carried into an image (継続・すべて継続: their place is
        another image's, core/obs/flows.carried_places) get their pixel
        (PIXEL_X・PIXEL_Y) found again where they lie on it once it is lined
        up (tsudo 2026-12-04: 「すべて継続のとき…継続のはこと実の画像がずれてたら、
        間違ったところに着くよね」): after 位置ずらし or クイック幾何補正 (or
        either taken back), and the first time an image open moved (a
        correction applied when it opened) has its records read. The records
        stay where they are on the map. An image whose records are not read
        yet (a shared store's other images) waits until they are.
        """
        dock = self.dock
        book = dock.book
        if book is None or dock.store_set is None or not book.loaded:
            return
        project = QgsProject.instance()
        self._lineup_layers = {i for i in self._lineup_layers if project.mapLayer(i) is not None}
        seen = self._lineup_seen.setdefault(id(book), set())
        for image in list(book.images):
            rasters = [layer for layer in (project.mapLayer(i) for i in image.layer_ids) if isinstance(layer, QgsRasterLayer)]
            if not rasters or book.needs_around(image.id):
                continue
            first = image.id not in seen
            seen.add(image.id)
            lined = {layer.id() for layer in rasters} & self._lineup_layers
            if not lined and not (first and any(layer.customProperty(shift_io.SOURCE) for layer in rasters)):
                continue
            self._lineup_layers -= lined
            dock.do(self.tr("継続の記録の画素位置"), lambda b, image_id=image.id: b.follow_lineup(image_id))

    def pyramid_switching(self, layer_ids) -> None:
        """
        Layers about to read their image without (or again with) its pyramid
        (壊れたピラミッド, qgis_io/overview_repair.py), or from its copy or COG
        (手元のコピー): their files let go of (Windows cannot replace a broken
        .ovr still open, nor delete the copy its COG takes the place of).
        """
        self.dock.image_gaps.let_go(list(layer_ids))

    def pyramid_switched(self, layer_ids) -> None:
        """Layers now reading their image another way: 画像の欠け read again on it (a broken pyramid read as no data)."""
        if self.dock.book is not None:
            QTimer.singleShot(0, self.dock.view_part.render)

    def image_closing(self, layer_ids) -> None:
        """
        Layers about to go (the layer removed, 「前の画像を閉じる」, a new project): the image of a form with something
        typed among them (tsudo 2026-11-28: with no other layer chosen, the form closed without a word and what was
        typed was lost). What the form says is kept at once in 「保存できなかった観測記録」 (QGIS quit before the
        question: still there, not sent by itself), then 保存 or 破棄 is asked, as when another image is chosen.
        """
        dock = self.dock
        form_part = dock.form_part
        # 画像の欠け: their files let go of at once (a file held open cannot be moved or deleted on Windows).
        dock.image_gaps.let_go(layer_ids)
        book, was = dock.book, form_part.form_image
        if book is None or was is None or form_part.pending is None:
            return
        image = next((i for i in book.images if i.id == was.id), was)
        ids = list(image.layer_ids)
        if not ids or not set(ids) <= set(layer_ids):
            return  # listed without its file (it stays), or a file of it stays open
        if not self.typed():
            form_part.close_form()  # (nothing typed: it goes with its image, other images open or not)
            return
        lon, lat, editing, source = form_part.pending
        values = form_part.form_values()
        title = form_part.form.title()
        kept = book.keep_typed(image, lon, lat, values, editing, source, draft=form_part.draft_id or None,
                               reason=self.tr("画像を閉じたときに入力中（未記録）"))
        form_part.close_form()
        dock.drafts_part.render_drafts()
        # Asked once QGIS is done removing (a timer of the dock's own: gone with it).
        timer = QTimer(dock)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._ask_closed_image(book, kept.id, image, title))
        timer.timeout.connect(timer.deleteLater)
        timer.start(0)

    def _ask_closed_image(self, book, draft_id: str, image, title: str) -> None:
        """保存 (recorded on the image closed) or 破棄 for what was typed when its image closed (_image_closing)."""
        dock = self.dock
        kept = book.draft(draft_id) if book is dock.book else None
        if kept is None:
            return  # sent or thrown away meanwhile, or another store
        answer = self.ask_unsaved(title, image.name, False)
        if answer == "discard":
            book.drop_draft(draft_id)
            dock.drafts_part.render_drafts()
            return
        r = kept.record
        values = FormValues(**{k: kept.values.get(k, "") for k in FormValues.__dataclass_fields__})
        try:
            read_quantity(values.quantity)
            for text in (values.length, values.width, values.heading):
                read_number(text)
        except ValueError:
            # (as the form: not saved without the number; it is put right in the form, from the list)
            dock.say(self.tr("「{t}」は数値が読み込み不可のため「保存できなかった観測記録」に保管（画像を開き直し、一覧からフォームで開いて修正）").format(t=title))
            return
        editing = book.record(kept.editing_id) if kept.editing_id else None
        source = book.record(kept.source_id) if kept.source_id else None
        if book.kind_problem(book.said_kind(values, editing)):
            dock.say(self.tr("「{t}」は分類が未選択のため「保存できなかった観測記録」に保管（画像を開き直し、一覧からフォームで開いて選択）").format(t=title))
            return
        asked = book.not_one_thing(image, values, editing, source)
        if asked:
            dock.say(self.tr("「{t}」は確認が必要なため「保存できなかった観測記録」に保管（{why}。画像を開き直し、一覧からフォームで開いて保存）").format(t=title, why=asked))
            return
        dock.do(self.tr("記録"), lambda b: b.submit(r.lon, r.lat, values, True, editing, source, draft=draft_id, image=image),
                lambda saved: dock.drafts_part.render_drafts() if saved is None else dock.many.use_record(saved), watch=True)

    def layer_renamed(self, node, _name: str) -> None:
        """A layer renamed in the layer panel: an image's (not from the catalog: its name shown, obs_images.shown_name)."""
        if self.dock.book is not None and QgsLayerTree.isLayer(node) and any(node.layerId() in i.layer_ids for i in self.dock.book.images):
            self.refresh_images()

    # ---- 「観測記録の画像にする」 (the layer panel's right-click; 操作性点検 1, tsudo 2026-11-23) ----

    def offer_record_on_action(self) -> None:
        """
        The right-click entry of the rasters that are neither from the catalog
        nor a map a server draws: a background GeoTIFF made an image to record
        on, or a raster with a time made a background (obs_images.is_image_layer).
        """
        self.record_on_action = QAction(self.tr("観測記録の画像にする"), self.dock)
        self.record_on_action.setObjectName("mikageRecordOn")
        self.record_on_action.setCheckable(True)
        self.record_on_action.setToolTip(self.tr(
            "オン: このレイヤーを観測記録の画像にする（撮像日時が読み込み不可の画像も）。オフ: 背景として扱い、記録先にしない"))
        self.record_on_action.triggered.connect(self._mark_record_on)
        self.dock.iface.addCustomActionForLayerType(self.record_on_action, "", QgsMapLayerType.RasterLayer, False)
        project = QgsProject.instance()
        project.layersAdded.connect(self._offer_record_on)
        self._offer_record_on(project.mapLayers().values())

    def withdraw_record_on_action(self) -> None:
        try:
            QgsProject.instance().layersAdded.disconnect(self._offer_record_on)
        except (TypeError, RuntimeError):
            pass
        self.dock.iface.removeCustomActionForLayerType(self.record_on_action)

    def _offer_record_on(self, layers) -> None:
        for layer in layers:
            if can_mark(layer):
                self.dock.iface.addCustomActionForLayer(self.record_on_action, layer)

    def _mark_record_on(self, on: bool) -> None:
        """「観測記録の画像にする」 on the layer chosen: it becomes the image recorded on (on), or a background (off)."""
        dock = self.dock
        layer = dock.iface.activeLayer()
        if not can_mark(layer):
            return
        set_record_on(layer, on)
        self.refresh_images()
        if on and dock.book is not None and dock.book.go_to_layer(layer.id()):
            self.went()

    def layer_chosen(self, layer) -> None:
        dock = self.dock
        if hasattr(self, "record_on_action"):
            self.record_on_action.setChecked(isinstance(layer, QgsRasterLayer) and is_image_layer(layer))
        if layer_changes.later(("observations", id(dock)), self._layers_settled):
            # (An image opening: followed once its layers are among the images, at the end.)
            self._chosen_while_held = True
            return
        if self._following or dock.book is None:
            return
        if layer is None:
            # A group chosen (QGIS has no active layer then): the image it holds, as when its layer is chosen (tsudo
            # 2026-12-21: 「レイヤーパネルで選択したら観測記録の方も切り替わってた」; an image of several files opened beside
            # another, its group chosen, stayed on the other too).
            layers = image_layers(self._chosen_group_image())
            if not layers:
                return
            layer = layers[0]
        typing_on = dock.form_part.form_image if self.typed() else None
        if typing_on is not None and layer is not None and layer.id() not in typing_on.layer_ids:
            # Something typed for another image: asked once QGIS is done (a layer removed in the layer panel makes
            # another one chosen while it is still there: 操作性点検の再検証 F10, 「元の画像に戻る」 offered to it).
            layer_id = layer.id()
            QTimer.singleShot(0, lambda: self._layer_chosen_later(layer_id))
            return
        self._follow_layer(layer)

    def panel_node_chosen(self, current, previous) -> None:
        """
        The layer panel's current node changed: a group chosen after another group (or after nothing) leaves QGIS's
        active layer none, so no currentLayerChanged comes; followed here as _layer_chosen(None). After a layer, that
        signal came already.
        """
        dock = self.dock
        view = image_group.layer_panel(dock.iface)
        if view is None or sip.isdeleted(dock):
            return
        try:
            was = view.index2node(previous) if previous is not None and previous.isValid() else None
            if QgsLayerTree.isLayer(was) and was.layer() is not None:
                return
            if dock.iface.activeLayer() is not None or image_group.chosen_group(dock.iface) is None:
                return
        except RuntimeError:  # (QGIS closing: the panel gone)
            return
        self.layer_chosen(None)

    def _layer_chosen_later(self, layer_id: str) -> None:
        """_layer_chosen with something typed, after QGIS's change: the layer still the one chosen."""
        dock = self.dock
        layer = QgsProject.instance().mapLayer(layer_id)
        active = dock.iface.activeLayer()
        if active is not None:
            still = active.id() == layer_id
        else:
            # A group chosen: an image of several files (its group chosen after its first layer, image_group.choose),
            # or a group holding the image chosen by hand.
            still = any(x.id() == layer_id for x in image_group.chosen_group_layers(dock.iface))
        if dock.book is None or layer is None or not still:
            return
        current, typing_on = dock.book.current, dock.form_part.form_image
        if typing_on is not None and current is not None and current.id != typing_on.id and layer_id in current.layer_ids:
            # There already: the form's image was removed, the images read again went to the layer chosen.
            self.went()
            return
        self._follow_layer(layer)

    def _chosen_group_image(self) -> Optional[ObservedImage]:
        """
        The image a group chosen in the layer panel holds: an image's of several files, a joined image's, a group of
        one's own with one image in it (its AI results and other layers beside it are fine). None when a layer or
        nothing is chosen, or the group holds no image or several.
        """
        book = self.dock.book
        ids = {x.id() for x in image_group.chosen_group_layers(self.dock.iface)}
        images = [i for i in book.images if ids & set(i.layer_ids)] if book is not None and ids else []
        return images[0] if len(images) == 1 else None

    def _follow_layer(self, layer) -> None:
        """The image of the layer chosen in the layer panel recorded on (a footprint's: the image without its file)."""
        dock = self.dock
        listed = listed_image_of(layer)
        if listed is not None and layer.id() in self.footprints.layer_ids():
            # An image without its file chosen by its footprint's layer.
            current = dock.book.current
            if (current is None or current.id != listed) and dock.book.go_to(listed):
                self.went()
            return
        if not isinstance(layer, QgsRasterLayer):
            return
        current = dock.book.current
        if current is not None and layer.id() in current.layer_ids:
            # Another of the record's images (its folder's): still the same image, the form stays open.
            return
        if dock.book.go_to_layer(layer.id()):
            self.went()

    def went(self) -> bool:
        """
        Another image: the form closes, the layer is chosen and drawn over the
        other images, 「この画像のみ」 follows; 「クリック記録」 goes on once the
        image is taken (分担). One's 担当 with records open on another image:
        back to it, asked closed first (hold_to_work). Something typed in the
        form not saved yet is asked about first (keep_typing): False when the
        user went back (nothing else done).
        """
        dock = self.dock
        modes_part = dock.modes_part
        if dock.ownership_part.hold_to_work():
            # One's 担当 with records not 完了: back to it, asked closed first (tsudo 2026-12-05: 離れられない).
            return False
        if self._keep_typing():
            return False
        dock.form_part.close_form()
        modes_part.clear_points()
        dock.many.went()
        image = dock.book.current if dock.book else None
        bar = dock.assignment_bar
        if dock.active and bar.needs_claim(image) and (dock.exercise_store is not None or not bar.open_elsewhere(image)):
            # Taken as recording goes on (one's 担当 on another image open: not yet; asked at the first change, tsudo
            # 2026-12-05: looking through the images stays free).
            if bar.shared:
                # 協業: recording goes on, the image is taken behind it.
                modes_part.claim_behind(image)
            else:
                modes_part.set_active(False)
                modes_part.set_active(True, quiet=True)
        # An image without its file: its footprint's layer (made now when just listed).
        self.show_footprints()
        footprint = self.footprints.layer_of(image.id) if image is not None and not image.file else None
        layers = image_layers(image) or ([footprint] if footprint is not None else [])
        if layers:
            active = dock.iface.activeLayer()
            held = self._chosen_group_image() if active is None else None
            if (active is None or active.id() not in {*image.layer_ids, *(x.id() for x in layers)}) and \
                    not image_group.group_chosen(dock.iface, layers) and (held is None or held.id != image.id):
                # An image of several files: its group (tsudo 2026-12-08, as when it opens).
                self._following = True
                try:
                    image_group.choose(dock.iface, layers)
                finally:
                    self._following = False
            if image is not None and image.file and dock.isVisible():
                # Once what chose it is done (a click in the layer panel moves no node under it).
                QTimer.singleShot(0, lambda image_id=image.id: self._bring_up(image_id))
        self.apply_only()
        dock.view_part.render()
        dock.refresh()
        return True

    def _bring_up(self, image_id: str) -> None:
        """
        The image recorded on drawn over the other images that cover it
        (image_order.bring_up; 操作性点検 10, tsudo 2026-11-23): the map shows
        the image the marks go on. The layer chosen stays chosen.
        """
        dock = self.dock
        if sip.isdeleted(dock):
            return  # the plugin turned off meanwhile
        book = dock.book
        image = book.current if book else None
        if image is None or image.id != image_id or not image.file or not dock.isVisible():
            return
        others = [layer_id for i in book.images if i.id != image.id for layer_id in i.layer_ids]
        active = dock.iface.activeLayer()
        layers = image_layers(image)
        # Its group chosen: the group moved is a copy, chosen again.
        grouped = image_group.group_chosen(dock.iface, layers)
        # A group of one's own holding it chosen (_chosen_group_image): its copy, as many groups up from the image.
        above = image_group.chosen_above(dock.iface, layers[0]) if layers and not grouped and active is None else None
        self._following = True
        try:
            if bring_up(image.layer_ids, others):
                if grouped:
                    image_group.choose_group(dock.iface, layers)
                elif above is not None:
                    image_group.choose_above(dock.iface, layers[0], above)
                elif active is not None and dock.iface.activeLayer() is not active:
                    dock.iface.setActiveLayer(active)
        finally:
            self._following = False

    def typed(self) -> bool:
        """Whether the form open has something typed since it opened (a record kept unsaved and opened again: always)."""
        form_part = self.dock.form_part
        return form_part.pending is not None and (form_part.filled is None or form_part.form_values() != form_part.filled)

    def _keep_typing(self) -> bool:
        """
        The image changed with something typed in the form for another one
        (操作性点検 2, tsudo 2026-11-23: it closed without a word): asked 保存
        (on the form's image, then on), 破棄 (then on) or 元の画像に戻る (the
        form's image chosen again, the form open as it was: True).
        """
        dock = self.dock
        form_part = dock.form_part
        book, was = dock.book, form_part.form_image
        image = book.current if book else None
        if book is None or was is None or (image is not None and image.id == was.id) or not self.typed():
            return False
        can_return = any(i.id == was.id and self._still_there(i) for i in book.images)
        answer = self.ask_unsaved(form_part.form.title(), was.name, can_return)
        if answer == "save":
            form_part.submit(image=next((i for i in book.images if i.id == was.id), was))
            if form_part.pending is None:
                return False
            answer = "back"  # (a number that cannot be read: the form stays open, on its image)
        if answer != "back" or not can_return:
            return False
        book.go_to(was.id)
        self.choose_layer_of(book.current)
        dock.view_part.render()
        return True

    def choose_layer_of(self, image) -> None:
        """The layer panel's choice put on an image's layer (gone back to it), not followed as a choice of the user's."""
        dock = self.dock
        layers = image_layers(image) if image is not None else []
        active = dock.iface.activeLayer()
        if layers and (active is None or active.id() not in image.layer_ids) and not image_group.group_chosen(dock.iface, layers):
            self._following = True
            try:
                image_group.choose(dock.iface, layers)
            finally:
                self._following = False

    def _still_there(self, image) -> bool:
        """Whether an image can be gone back to: one listed without its file, or with a layer in the layer panel."""
        ids = list(image.layer_ids)
        if not ids:
            return True
        root = QgsProject.instance().layerTreeRoot()
        return any(root.findLayer(x) is not None for x in ids)

    def ask_unsaved(self, title: str, image_name: str, can_return: bool) -> str:
        """「保存」「破棄」「元の画像に戻る」 for what is typed in the form: 'save', 'discard' or 'back' (also Esc)."""
        lines = [self.tr("入力中の「{t}」は未保存").format(t=title),
                 self.tr("保存: 元の画像（{n}）に記録してから移動").format(n=image_name),
                 self.tr("破棄: 入力を破棄して移動")]
        if can_return:
            lines.append(self.tr("元の画像に戻る: 移動せずに入力を続ける"))
        return self._ask_about_typed(lines, self.tr("元の画像に戻る") if can_return else "")

    def form_holds(self, editing=None, source=None) -> bool:
        """Whether the form open is that record's (`editing`) or that thing's carried over (`source`) already."""
        if self.dock.form_part.pending is None:
            return False
        _lon, _lat, open_editing, open_source = self.dock.form_part.pending
        return (editing is not None and open_editing is not None and open_editing.id == editing.id) or (
            source is not None and open_source is not None and open_source.id == source.id)

    def named(self, o) -> str:
        """A record as asked about (_let_form_go): its thing's name, else its kind."""
        return o.object_name or o.kind or self.tr("記録")

    def let_form_go(self, doing: str) -> bool:
        """
        Something else about to take the form's place or end it, `doing` (操作性点検の再検証 R2〜R7, tsudo
        2026-11-23: a map click elsewhere, a mark, 「クリック記録」 off, 確認・不可範囲, the store, 連続 closed it
        without a word): with something typed, 保存 (on the form's image), 破棄 or 入力に戻る asked first.
        False: the form stays as it is and nothing else is done (入力に戻る, or a number that cannot be read).
        """
        dock = self.dock
        form_part = dock.form_part
        if form_part.pending is None or not self.typed():
            return True
        answer = self.ask_leave(form_part.form.title(), doing)
        if answer == "save":
            form_part.submit(image=form_part.form_image)
            return form_part.pending is None
        if answer == "back":
            dock.raise_()
            dock.reveal(form_part.form)
            return False
        return True

    def ask_leave(self, title: str, doing: str) -> str:
        """「保存」「破棄」「入力に戻る」 before `doing` (「クリック記録を停止する」…): 'save', 'discard' or 'back' (also Esc)."""
        lines = [self.tr("入力中の「{t}」は未保存").format(t=title),
                 self.tr("保存: 記録してから{d}").format(d=doing),
                 self.tr("破棄: 入力を破棄して{d}").format(d=doing),
                 self.tr("入力に戻る: {d}のを中止し、入力を続ける").format(d=doing)]
        return self._ask_about_typed(lines, self.tr("入力に戻る"))

    def _ask_about_typed(self, lines: list, back_label: str) -> str:
        """The question of ask_unsaved and ask_leave: 保存, 破棄 and `back_label` (none: not offered; Esc saves)."""
        box = QMessageBox(QMessageBox.Icon.Question, self.tr("観測記録"), plain_tip("\n".join(lines)), parent=self.dock)
        save = box.addButton(self.tr("保存"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("破棄"), QMessageBox.ButtonRole.DestructiveRole)
        back = box.addButton(back_label, QMessageBox.ButtonRole.RejectRole) if back_label else None
        box.setDefaultButton(back or save)
        box.setEscapeButton(back or save)
        box.exec()
        clicked = box.clickedButton()
        return "save" if clicked is save else "back" if back is not None and clicked is back else "discard" if clicked is not None else "back"

    def toggle_recording(self) -> None:
        """Starts recording, or ends it (「記録」 pressed)."""
        self.dock.modes_part.record_button.setChecked(not self.dock.active)

    def step(self, by: int) -> Optional[ObservedImage]:
        """The next (or previous) image in time (one without its file: the map moves to it when it is out of view)."""
        dock = self.dock
        if dock.book is None:
            return None
        before = dock.book.current
        image = dock.book.step(by)
        if image is not None and before is not None and image.id == before.id:
            # ▶ on the last image (◀ on the first): nothing changes, a form being typed stays.
            return image
        if self.went():
            self.show_image_area(image)
        return dock.book.current

    def list_catalog_images(self, images: list, replacing: Sequence[str] = ()) -> Optional[ObservedImage]:
        """
        The catalog's 「ファイルなしで記録」: its images (core.obs.model.ListedImage,
        their ids, times and footprints as the catalog says) listed without
        their files, the first one recorded on; the dock comes forward and
        the map moves to it. The images of `replacing` (those the catalog
        listed before, with 「前の画像を閉じる」) go off the list then, their
        footprints' layers with them; their records stay.
        """
        dock = self.dock
        if dock.book is None:
            return None
        entry = dock.book.list_images(images, replacing)
        if entry is None:
            return None
        self.list_button.setChecked(False)
        if not dock.isVisible():
            dock.show()
        dock.raise_()
        if self.went():
            self.show_image_area(entry, always=True)
        return entry

    def show_image_area(self, image: Optional[ObservedImage], always: bool = False) -> None:
        """Moves the map to an image without its file that has a footprint (unless already in view, `always` aside)."""
        dock = self.dock
        if image is None or image.file or not image.box:
            return
        west, south, east, north = image.box
        box = QgsRectangle(west, south, east, north)
        transform = from_wgs84(dock.canvas.mapSettings().destinationCrs())
        try:
            extent = transform.transformBoundingBox(box)
        except Exception:  # noqa: BLE001 (a footprint the map's CRS cannot show)
            return
        if not always and dock.canvas.extent().intersects(extent):
            return
        rotation = dock.canvas.rotation()
        if extent.isEmpty():
            extent = extent.buffered(max(dock.canvas.mapUnitsPerPixel() * 200, 1e-6))
        elif abs(rotation) > 1e-9:
            # A turned map (画像カタログ「向き」): the footprint fitted to the turned view (QGIS's extent is before the rotation).
            extent = fitted_boxes([(box, WGS84)], dock.canvas.mapSettings().destinationCrs(), rotation, 1.2) or extent
        else:
            extent.scale(1.2)
        dock.canvas.setExtent(extent)
        dock.canvas.refresh()

    def go_to(self, image_id: str) -> bool:
        if self.dock.book is None or not self.dock.book.go_to(image_id):
            return False
        return self.went()

    def _image_chosen(self, index: int) -> None:
        dock = self.dock
        if dock.book and 0 <= index < len(dock.book.images):
            if dock.book.current is not None and dock.book.images[index].id == dock.book.current.id:
                return  # the image recorded on chosen again: nothing changes
            dock.book.current = dock.book.images[index]
            if self.went():
                self.show_image_area(dock.book.current)

    def _toggle_list_form(self, on: bool) -> None:
        dock = self.dock
        self.list_form.setVisible(on)
        if not on:
            return
        image = dock.book.current if dock.book else None
        listed = image is not None and not image.file
        self.list_id.setText(image.id if listed else "")
        self.list_name.setText(image.name if listed and image.name != image.id else "")
        self.list_time_known.setChecked(bool(listed and image.time is not None))
        self.list_time.set_ms(image.time if listed and image.time is not None else None)
        self.list_box.setChecked(bool(listed and image.box))
        self.unlist_button.setVisible(listed)
        if dock.book:
            self.recorded_model.setStringList([i.id for i in dock.book.recorded_images()])
        self.list_id.setFocus()

    def _list_from_form(self) -> None:
        dock = self.dock
        if dock.book is None:
            return
        image_id = self.list_id.text().strip()
        known = next((i for i in dock.book.recorded_images() if i.id == image_id), None)
        time = _ms_of(self.list_time) if self.list_time_known.isChecked() else (known.time if known else None)
        box = self.map_box() if self.list_box.isChecked() else None
        current = dock.book.current
        replacing = current.id if current is not None and not current.file else None
        name = self.list_name.text().strip() or (known.name if known else "")
        if dock.book.list_image(image_id, name, time, box, replacing=replacing) is not None:
            self.list_button.setChecked(False)
            self.went()

    def unlist(self) -> None:
        dock = self.dock
        image = dock.book.current if dock.book else None
        if image is not None and not image.file and dock.book.unlist_image(image.id):
            self.list_button.setChecked(False)
            self.went()

    def show_footprints(self) -> None:
        """The layers of the images without their files as the list is now (nothing done when it did not change)."""
        book = self.dock.book
        image = book.current if book else None
        self.footprints.show(book.listed if book else [], image.id if image is not None else None, book.label if book else "")

    def footprints_removed(self, image_ids: list[str]) -> None:
        """
        Layers of images without their files removed by hand (tsudo 2026-11-18:
        これを消すことで、観測記録の方からも外れる): those images off the
        list, their records kept, as 「一覧から除外」. Told while the layers
        are being removed: the dock follows once they are gone.
        """
        book = self.dock.book
        if book is None:
            return
        was = book.current
        if not book.unlist_images(image_ids):
            return
        now = book.current
        moved = was is None or now is None or now.id != was.id or now.layer_ids != was.layer_ids
        QTimer.singleShot(0, lambda: self._unlisted(book, moved))

    def unlist_catalog_images(self, image_ids: Sequence[str]) -> int:
        """
        Images the catalog listed without their files taken off the list (its
        「前の画像を閉じる」, the next image opened with its files), their
        footprints' layers with them: how many were on it. Their records stay.
        """
        book = self.dock.book
        if book is None:
            return 0
        was = book.current
        count = book.unlist_images(image_ids)
        if count:
            now = book.current
            self._unlisted(book, was is None or now is None or now.id != was.id or now.layer_ids != was.layer_ids)
        return count

    def listed_layer(self, image_id: str):
        """The footprint's layer of an image listed without its file (the catalog's 「向き」 turns the map for it), None for none."""
        return self.footprints.layer_of(image_id)

    def _unlisted(self, book: ObservationBook, moved: bool) -> None:
        dock = self.dock
        if sip.isdeleted(dock) or dock.book is not book:  # (the plugin stopped before the layers were gone)
            return
        if moved:
            self.list_button.setChecked(False)
            self.went()
        else:
            dock.view_part.render()

    def set_image_time(self) -> None:
        dock = self.dock
        image = dock.book.current if dock.book else None
        if image is None:
            return
        t = _ms_of(self.time_input)
        for layer in image_layers(image):
            set_manual_time(layer, t)
        dock.do(self.tr("撮像日時の入力"), lambda b: b.set_image_time(t))

    def set_image_satellite(self) -> None:
        """「衛星不明（入力）」: the 衛星名 typed (or chosen) for the image recorded on; its records and areas without one get it."""
        dock = self.dock
        image = dock.book.current if dock.book else None
        name = " ".join(self.satellite_input.currentText().split())
        if image is None:
            return
        if not name:
            dock.show_status(self.tr("衛星名を入力（例: WV03）"))
            return
        for layer in image_layers(image):
            set_typed_satellite(layer, name)
        self.satellite_input.setEditText("")
        dock.do(self.tr("衛星名の入力"), lambda b: b.set_image_satellite(name))

    def apply_only(self, *_args) -> None:
        """
        「この画像のみ」: only the current image's layers show among the images
        (a record's images in its folder all; backgrounds stay; an image without its file: its footprint's
        layer, the other footprints hidden too); the others come back as they were.
        """
        dock = self.dock
        root = QgsProject.instance().layerTreeRoot()
        footprints = self.footprints.layer_ids()
        # The images' layers only: a background (a GeoTIFF, tiles) stays as it is (操作性点検 1, 2026-11-23).
        images = {layer_id for i in (dock.book.images if dock.book else ()) for layer_id in i.layer_ids} | set(footprints)
        image = dock.book.current if dock.book else None
        if dock.overlay_part.only.isChecked() and image is not None and dock.isVisible():
            if self._shown is None:
                self._shown = {}
            footprint = self.footprints.layer_of(image.id)
            keep = {*image.layer_ids, *((footprint.id(),) if footprint is not None else ())}
            for layer_id in [x for x in self._shown if x not in images]:
                # Made a background meanwhile: as it was.
                node = root.findLayer(layer_id)
                visible = self._shown.pop(layer_id)
                if node is not None:
                    node.setItemVisibilityChecked(visible)
            for layer_id in images:
                node = root.findLayer(layer_id)
                if node is None:
                    continue
                self._shown.setdefault(layer_id, node.itemVisibilityChecked())
                node.setItemVisibilityChecked(layer_id in keep)
        elif self._shown is not None:
            for layer_id, visible in self._shown.items():
                node = root.findLayer(layer_id)
                if node is not None:
                    node.setItemVisibilityChecked(visible)
            self._shown = None

    def view_box(self) -> Optional[list[float]]:
        """The map's view in WGS 84 ([west, south, east, north]): 「表示範囲だけ」 of 「可動部の状態」."""
        return self.map_box()

    def map_box(self) -> Optional[list[float]]:
        """The map's view in WGS 84; None when it shows nothing yet (QGIS just started, no layer)."""
        e = view_box(self.dock.canvas)
        if e.isNull():
            return None
        return [e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum()]
