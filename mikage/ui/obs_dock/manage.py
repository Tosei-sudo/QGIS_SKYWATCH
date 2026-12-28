"""
観測記録ドックの「管理」のタブ (ui/obs_dock; tsudo 2026-12-01): looking back, the outputs and the settings, what is not
done image by image. A part of the dock (part.py).
"""
from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QRadioButton, QVBoxLayout, QWidget,
)

from ...qgis_io import settings
from ...qgis_io.prefs import observations as obs_prefs
from ..flow_layout import FlowLayout
from .common import button
from .part import Part


class ManagePart(Part):
    """観測記録ドックの「管理」のタブ."""

    def build_tab(self, page: QWidget) -> None:
        """The tab (tsudo 2026-12-01; the 「詳細」 fold under the list before)."""
        manage = QVBoxLayout(page)
        manage.setContentsMargins(0, 6, 0, 0)
        self._build_look(manage)
        self._build_output(manage)
        self._build_settings(manage)
        manage.addStretch(1)

    def _build_look(self, manage: QVBoxLayout) -> None:
        """「閲覧」."""
        dock = self.dock
        tr = self.tr
        look = QGroupBox(tr("閲覧"))
        lv = QVBoxLayout(look)
        # 「自分の記録」 (tsudo 2026-11-18: 過去の自分がどの画像のどの観測結果を作ったのかがわかりにくい).
        self.my_records_button = button(tr("自分の記録…"), tr("自分の記録を、画像をまたいで一覧で表示。ダブルクリックで画像を開いて記録を編集"),
                                        lambda: dock.records_part.open_my_records())
        # 「分類なしの記録」 (分類の必須化, tsudo 2026-12-24): those kept before a class was required, put right here.
        self.unclassed_button = button(tr("分類なしの記録…"), tr("分類が未選択か、分類体系にない種別の記録を、画像をまたいで一覧で表示して、分類を設定"),
                                       lambda: dock.records_part.open_unclassed())
        self.reload_button = button(tr("最新を取得"), tr("最新の記録と、この画像の分担を取得（他の人の分も）"), dock.reload)
        line = FlowLayout()
        line.addWidget(self.my_records_button)
        line.addWidget(self.unclassed_button)
        line.addWidget(self.reload_button)
        lv.addLayout(line)
        self.deleted_check = QCheckBox(tr("削除済みも表示"))
        self.deleted_check.setToolTip(tr("削除した記録と不可範囲も一覧と地図に表示（行の「復元」で削除の取り消しが可能）"))
        self.deleted_check.toggled.connect(lambda _on: dock.view_part.render())
        lv.addWidget(self.deleted_check)
        manage.addWidget(look)

    def _build_output(self, manage: QVBoxLayout) -> None:
        """「出力」."""
        outputs_part = self.dock.outputs_part
        tr = self.tr
        self.output_box = out = QGroupBox(tr("出力"))
        line = FlowLayout()
        QVBoxLayout(out).addLayout(line)
        line.addWidget(button(tr("報告書…"), tr("期間・分類・確度で絞って報告書を作成（保存・印刷）"), outputs_part.open_report))
        line.addWidget(button(tr("通報…"), tr("通報の条件に合う記録から通報文を作成"), lambda: outputs_part.open_alerts()))
        line.addWidget(button(tr("書き出し…"), tr("期間・場所・大分類で絞って、CSV か JSON に保存"), lambda: outputs_part.open_export()))
        line.addWidget(button(tr("レイヤーとして追加"), tr("記録と対象物の流れを、レイヤーとして地図に追加"), outputs_part.to_layers))
        manage.addWidget(out)

    def _build_settings(self, manage: QVBoxLayout) -> None:
        """「設定」."""
        dock = self.dock
        tr = self.tr
        setting = QGroupBox(tr("設定"))
        sf = QFormLayout(setting)
        # The name typed, else the user name (USERNAME, tsudo 2026-11-25): shown as it is written on the records.
        self.observer_input = QLineEdit(settings.recorder_shown())
        self.observer_input.setToolTip(tr("記録に付ける名前。既定は Windows のユーザー名。空欄にするとユーザー名に戻る"))
        self.observer_input.editingFinished.connect(dock.observer_typed)
        self.observer_label = QLabel(tr("記録者"))
        sf.addRow(self.observer_label, self.observer_input)
        # tsudo 2026-12-25: 「長くなってもボタンがいい人もいるみたいだから、オプションでリストかボタンもできるように」; the list by default.
        self.kind_list_radio, self.kind_buttons_radio = QRadioButton(tr("リスト")), QRadioButton(tr("ボタン"))
        self.kind_list_radio.setToolTip(tr("選択肢が 16 を超える分類の段は、リストから選ぶ（PC ごとに記憶）"))
        self.kind_buttons_radio.setToolTip(tr("分類の段は、選択肢がいくつあっても折り返してすべてボタンで並べる。多いほどフォームは縦に長くなる。\n"
                                              "個体は変わらず 24 個までで、残りは「ほか n ▾」から（PC ごとに記憶）"))
        (self.kind_buttons_radio if obs_prefs.kind_buttons() else self.kind_list_radio).setChecked(True)
        self.kind_buttons_radio.toggled.connect(dock.form_part.set_kind_buttons)
        self.kind_way = QWidget()
        way = QHBoxLayout(self.kind_way)
        way.setContentsMargins(0, 0, 0, 0)
        way.addWidget(self.kind_list_radio)
        way.addWidget(self.kind_buttons_radio)
        way.addStretch(1)
        self.kind_way_label = QLabel(tr("分類の選択肢が多いとき"))
        sf.addRow(self.kind_way_label, self.kind_way)
        # Opt-out (tsudo 2026-12-15: 「表示範囲の観測記録だけを出す方法があってもいいかも」「設定の中にオプトアウトで」).
        self.in_view_check = QCheckBox(tr("一覧は地図の表示範囲の記録だけ"))
        self.in_view_check.setToolTip(tr("オン（最初）のとき、「記録」タブの一覧は地図に見えている範囲の記録・前後の画像の対象物・不可範囲だけを表示し、"
                                         "地図を動かすと追従。フォームで開いている記録と選んだ行は範囲の外でも残る。\n"
                                         "前後の画像の対象物が範囲の外にあるときは「範囲内を継続」「範囲内を消失」になり、範囲内の対象物だけを記録。\n"
                                         "オフのとき、画像全体を表示（PC ごとに記憶）"))
        self.in_view_check.setChecked(obs_prefs.list_in_view())
        self.in_view_check.toggled.connect(dock.in_view_part.set_list_in_view)
        sf.addRow(self.in_view_check)
        # Opt-in (tsudo 2026-12-02: 次の観測記録を作るとき、モノの引き継ぎ…をオプトインにしたい): a new record starts empty.
        self.carry_check = QCheckBox(tr("新規の記録は前回の値から始める"))
        self.carry_check.setToolTip(tr("オンのとき、新規の記録は前回記録した種別・活動・確度から始まる（同じ種類を続けて記録するとき）。"
                                       "確度は、設定ファイルに初期値があればそちらを優先。\n"
                                       "オフ（最初）は空から始まる。継続・記録の編集・連続記録には関係しない（PC ごとに記憶）"))
        self.carry_check.setChecked(obs_prefs.carry_last_values())
        self.carry_check.toggled.connect(obs_prefs.set_carry_last_values)
        sf.addRow(self.carry_check)
        # Opt-in (tsudo 2026-12-02: 一回確定したら記録モードが外せるオプションがほしい; 置き場所は管理タブ): recording goes on by default.
        self.stop_after_check = QCheckBox(tr("記録したらクリック記録を止める"))
        self.stop_after_check.setToolTip(tr("オンのとき、フォームで記録・継続・更新（Enter）や消失・不可を確定すると「クリック記録」が止まり、"
                                            "すぐ地図を移動可能。次の記録は R か「クリック記録」で始める。\n"
                                            "オフ（最初）は止まらずに次の記録を継続可能。連続・並べるの間は止めない（PC ごとに記憶）"))
        self.stop_after_check.setChecked(obs_prefs.stop_after_record())
        self.stop_after_check.toggled.connect(obs_prefs.set_stop_after_record)
        sf.addRow(self.stop_after_check)
        # Opt-out (tsudo 2026-12-05: 完了を記録したら、観測記録の作成モードから抜けるオプション。オプトアウト): on by default.
        self.stop_after_done_check = QCheckBox(tr("担当を完了したらクリック記録を止める"))
        self.stop_after_done_check.setToolTip(tr("オン（最初）のとき、「点検して完了」で担当を完了すると「クリック記録」が止まり、地図の道具に戻る。"
                                                 "次の画像では R か「クリック記録」で始める。\n"
                                                 "オフのとき、完了しても「クリック記録」は続く（PC ごとに記憶）"))
        self.stop_after_done_check.setChecked(obs_prefs.stop_after_done())
        self.stop_after_done_check.toggled.connect(obs_prefs.set_stop_after_done)
        sf.addRow(self.stop_after_done_check)
        self.taxonomy_button = button(tr("分類体系の編集…"), tr("分類体系を編集"),
                                      lambda: dock.edit_taxonomy and dock.edit_taxonomy(dock.records_part.class_filter))
        self.clear_button = button(tr("この PC の記録を消去…"), tr("この PC の記録と不可範囲を消去（復元不可）"),
                                   lambda: dock.records_part.clear_local())
        line = FlowLayout()
        line.addWidget(self.taxonomy_button)
        line.addWidget(self.clear_button)
        sf.addRow(line)
        manage.addWidget(setting)
