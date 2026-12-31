"""
「Python API リファレンス」 (tsudo, 2026-11-08): what `plugin.api` has, in
Japanese, with an example each, for the Python console and Processing
scripts. The functions' arguments are read from the code itself when the
page is shown (ui/api_reference_dialog.py), so they cannot go out of date;
the texts here are checked against PluginApi by the tests (every name of it
has an entry, every member named exists).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import edition

#: How a script gets the API (the plugin's id: 「mikage_training」 in MIKAGE 練習版).
HOW_TO = ('import qgis.utils\n'
          f'api = qgis.utils.plugins["{edition.plugin_id()}"].api')


@dataclass
class Entry:
    #: The name in PluginApi (`observations`, `image_catalog` …), or a name of its own for the extra pages ("processing:…").
    name: str
    group: str
    title: str
    text: str
    example: str = ""
    #: The members of a dock / tool shown with their arguments (method or attribute names).
    members: list[str] = field(default_factory=list)


GROUPS = ["はじめに", "観測記録の関数", "ドックと道具", "設定", "プロセシング", "式の関数"]

ENTRIES: list[Entry] = [
    Entry("intro", "はじめに", "API の取得方法", "Python コンソール（プラグイン ▸ Python コンソール）やプロセシングのスクリプトから使用。"
          "観測記録の関数は、観測記録ドックで選択した保存先が対象。日時は ISO 8601 の文字列（例 2026-11-08T09:00:00+09:00）。",
          HOW_TO + "\napi.observation_images()"),

    # ---- 観測記録の関数 ----
    Entry("observations", "観測記録の関数", "記録の一覧", "記録を辞書の一覧で返す。画像・対象物・種別・期間で絞り込み可能。",
          'api.observations(kind="船舶", start="2026-10-01", end="2026-10-31")'),
    Entry("observed_things", "観測記録の関数", "対象物と流れ", "対象物ごとに、確認した画像と移動の流れ。", 'api.observed_things(kind="船舶")'),
    Entry("observation_images", "観測記録の関数", "記録する画像の一覧", "開いている画像と一覧に加えた画像（撮像日時順）。", "api.observation_images()"),
    Entry("observe_image", "観測記録の関数", "記録する画像を選択", "以後の add_observation の対象の画像を画像 ID で選択。", 'api.observe_image("d2.tif")'),
    Entry("add_observation", "観測記録の関数", "記録を追加", "経度・緯度に記録を 1 件追加。省略した種別・活動・確度は前回の値。quantity でまとめた数（数量、省略は 1）。",
          'rec = api.add_observation(139.7, 35.6, object="あおば", kind="船舶 > 護衛艦", activity="停泊")'),
    Entry("update_observation", "観測記録の関数", "記録を変更", "記録 ID の記録の種別・活動・確度・備考・位置・長さ・数量などを変更（名前は rename_observed_thing）。",
          'api.update_observation(rec["id"], note="修正済み", confidence="確定")'),
    Entry("rename_observed_thing", "観測記録の関数", "対象物の名前を変更", "対象物 ID の対象物の名前を、すべての画像の記録で変更。",
          'api.rename_observed_thing(rec["objectId"], "あおば（DDH）")'),
    Entry("delete_observations", "観測記録の関数", "記録を削除", "記録 ID の一覧を削除（保存先が対応していれば削除済みとして残る）。", 'api.delete_observations([rec["id"]])'),
    Entry("clear_observations", "観測記録の関数", "ローカルの記録を消去", "ローカルの保存先の記録を完全に消去（deleted_only=True で削除済みのみ）。",
          "api.clear_observations(deleted_only=True)"),
    Entry("observation_candidates", "観測記録の関数", "同一候補", "その位置・種別・長さに合う、前の画像の同じ対象物の候補。", 'api.observation_candidates(139.7, 35.6, kind="船舶")'),
    Entry("confidences", "観測記録の関数", "確度の段階", "設定ファイルの確度の段階（名前・色・説明）。", "api.confidences()"),
    Entry("unseen_areas", "観測記録の関数", "不可範囲の一覧", "画像ごとの、雲などで見えなかった範囲。", 'api.unseen_areas(image="d2.tif")'),
    Entry("add_unseen_area", "観測記録の関数", "不可範囲を追加", "矩形（bbox）か多角形と理由で不可範囲を追加（中の前後の画像の対象物は不可として記録）。",
          'api.add_unseen_area(bbox=[139.69, 35.59, 139.72, 35.62], reason="雲")'),
    Entry("delete_unseen_areas", "観測記録の関数", "不可範囲を削除", "不可範囲 ID の一覧を削除（中の不可の記録も削除）。", 'api.delete_unseen_areas(["a1"])'),
    Entry("observation_report", "観測記録の関数", "報告書", "期間・種別の記録を報告書（地図付き HTML）として出力。", 'api.observation_report(title="週報", save="/tmp/週報.html")'),
    Entry("import_taxonomy", "観測記録の関数", "分類体系の取り込み（表から）",
          "CSV・Excel のファイル、またはレイヤーの表（大分類から階層ごとの列）を分類体系に取り込む。save=False（既定）は試行のみで、"
          "各分類の処理内容（summary・classes・errors）を返す。save=True で保存（取り込み前の分類体系は控えの JSON に保存）。"
          "uses は列ごとの使い方（「階層 1」「既知の個体」「諸元: 全長」「使用しない」など。省略で列名から推測）、mode は \"add\"（追加・更新）か \"replace\"（置き換え）。",
          'r = api.import_taxonomy("C:/data/分類一覧.xlsx", sheet="分類一覧")\nprint(r["summary"])\napi.import_taxonomy("C:/data/分類一覧.xlsx", save=True)'),

    Entry("known_individuals", "観測記録の関数", "既知の個体の一覧",
          "分類体系の既知の個体（分類・名前・別名・個体の諸元・参考写真・備考・ID）。kind でその分類と下位、name でその名前か別名の個体（全角・半角などの差は無視）。",
          'api.known_individuals(kind="船舶 > 護衛艦")\napi.known_individuals(name="DDH-184")'),
    Entry("set_individual", "観測記録の関数", "既知の個体を追加・変更",
          "分類に既知の個体を追加し（その名前の個体がなければ）、別名（一覧か読点区切り）・諸元（{項目: 値}、空で消去）・備考を設定。"
          "new_name で名前を変更（記録に以前の名前がある場合は別名として残る）。保存先に個体の表がない場合、別名・諸元などは保存されない。",
          'api.set_individual("船舶 > 護衛艦 > いずも型", "かが", aliases=["DDH-184", "Kaga"], specs={"番号": "184"})'),
    Entry("import_reference_infos", "観測記録の関数", "参考情報の取り込み（JSON から）",
          "JSON ファイル（形式は mikage/resources/schemas/reference-info.schema.json）の参考情報を一括で登録・更新。"
          "save=False（既定）は試行のみで、各行の処理内容（summary・rows・notes。ファイル全体が使用不可の場合は problems）を返す。"
          "save=True で保存し、added・updated・links・failures・aliases も返す。"
          "地名が見つからない（または 2 つある）行は地名なしで取り込み、元の表記をメモに「地名（未紐付け）: …」と記録（rows の warnings に表示）。"
          "areas={表記: 管理番号か地名, 表記: None} で、表記を既存の地名に紐付けるか、地名なしに設定"
          "（見つからなかった表記は、紐付けた地名の別名に追加。add_aliases=False で追加なし）。結果の areas が地名の対応。",
          'r = api.import_reference_infos("C:/data/航行警報.json")\nprint(r["summary"])\n'
          'api.import_reference_infos("C:/data/航行警報.json", save=True, areas={"横須賀新港": "NA-000012", "沖合": None})'),

    # ---- ドックと道具 ----
    Entry("observation_dock", "ドックと道具", "観測記録ドック",
          "ドックそのもの。記録の本体は book（記録・画像・分類体系）。画像を選択するまで記録は読み込まないため、book.records は read_now() の実行後に使用。"
          "一括取り込みは open_import()。"
          "他のプラグイン（ペンタブレットの mikage-pen など）が計測した長さ・幅・向きで記録フォームを開くには measured_on_map"
          "（範囲 ring の中に白抜きの印が 1 つの場合は継続、この画像の記録が 1 つの場合は更新、開いているフォームの位置が範囲内の場合は再計測）。"
          "click_on_map はマウスのクリックと同じ、flip_heading はフォームの向きを 180° 回す。",
          "dock = api.observation_dock\nlen(dock.read_now().records)\n"
          "dock.measured_on_map(139.70, 35.60, 120.0, 45.0, width=18.0)",
          ["book", "read_now", "save_csv", "to_layers", "set_observer", "open_export", "open_import", "bulk_edit", "views",
           "form_open", "measured_on_map", "click_on_map", "flip_heading"]),
    Entry("image_catalog", "ドックと道具", "画像カタログ", "画像の検索・一覧・表示。", "api.image_catalog.search()\n[r.id for r in api.image_catalog.records]",
          ["search", "read_more", "records", "choose", "open_records", "find_similar", "add_layer", "views"]),
    Entry("catalog", "ドックと道具", "画像カタログ（スクリプト用）",
          "画面を使わずに画像カタログを検索し、画像のファイルの場所・ファイルの情報・地図に追加しないレイヤーを取得（画像を 1 枚ずつ開かずに処理する場合）。"
          "search の条件は引数（acquired_from・acquired_to・registered_from…・sensor（一覧も可）・max_angle・azimuth_from・azimuth_to・keyword・where）で、"
          "全件をページ送りで読み込み（limit で上限を指定）。catalog はラベル・グループ名・URL（省略時は「すべてのカタログ」と同じ横断検索）、"
          "area はベクターレイヤー（selected_only=True で選択した地物）・ジオメトリ（crs で座標系）・WKT・[西, 南, 東, 北]。"
          "結果は新しい順の CatalogRecord の一覧（notes に対象外のカタログなど）。records_by_ids は画像 ID の一覧から（見つからない ID は missing）。"
          "images は観測記録と同じ単位の画像（結合画像は 1 枚）にまとめてファイルの場所を求める（画面は表示しない。場所が不明の画像は problem に理由を記録。"
          "フォルダの対応は、事前に画像カタログドックで画像を開いて選択）。raster_info は GDAL でファイルの先頭のみを読み込み（大きさ・バンド・座標系・位置情報の種類・範囲・画素の大きさ）。"
          "layers はカタログの「開く」と同じ印（画像 ID・IMAGE_FILE など）を付けた、地図に追加しないラスターレイヤー。プロセシングのツールに直接渡すことが可能。"
          "Python コンソールからは、バックグラウンドの処理の完了を待って結果を返す（QGIS は停止しない。失敗・取消は CatalogScriptError）。then= を指定すると、待たずに戻り、完了後に呼び出す。"
          "プロセシングのアルゴリズムの中からは直接実行可能。",
          'found = api.catalog.search(acquired_from="2026-11-01", acquired_to="2026-11-30", sensor="ASNARO-2")\n'
          'images = [i for i in api.catalog.images(found) if i.ok]\n'
          'print([(i.image_id, i.paths) for i in images])\n'
          'print(api.catalog.raster_info(images[0])[0].width)\n'
          'import processing\n'
          'processing.run("mikage:records_to_pixel_boxes", {"IMAGES": api.catalog.layers(images), "OUTPUT": "C:/data/boxes.geojson"})',
          ["catalogs", "search", "records_by_ids", "images", "raster_info", "layers"]),
    Entry("notices", "ドックと道具", "通知", "撮像計画のリマインダー・通報・建物・依頼。", "print([n.text for n in api.notices.store().notices()])",
          ["store", "refresh"]),
    Entry("imaging_plan", "ドックと道具", "撮像計画", "地点を撮像できる衛星と時刻の計算。", "api.imaging_plan.set_point(139.7, 35.6)\napi.imaging_plan.run()",
          ["plan", "shown", "run", "set_point", "csv_text", "add_layer", "to_requests"]),
    Entry("moving_targets", "ドックと道具", "移動目標撮像計画", "点のレイヤー（指定なしの場合は選択中のレイヤー）の移動目標の撮像計画を開く。", "dialog = api.moving_targets()"),
    Entry("satellite_pass", "ドックと道具", "衛星パス", "衛星の軌跡と時刻。", "api.satellite_pass.draw()", ["tracks", "choose", "set_time", "draw", "add_layer"]),
    Entry("sight", "ドックと道具", "見通し",
          "建物の開口部や隙間から内部の点が見える方位と角度（窓）と、窓に入る撮像機会。選択した回から臨時依頼を作成。"
          "設定ファイルに sight がある場合は、対象・開口部を表に保存し、周辺の建物（平面形と高さ・3D）から窓を作成。",
          "from mikage.core.plan.api import SightBox\napi.sight.set_point(139.7, 35.6)\n"
          "api.sight.set_box(SightBox(facing=90, width=30, bottom=0, top=5, depth=3, block_distance=8, block_height=10))\napi.sight.run()",
          ["box", "set_box", "set_point", "run", "result", "shown", "chosen", "request", "window", "buildings", "openings", "opening",
           "targets", "choose_target", "save_target", "read_buildings", "save_opening", "add_click"]),
    Entry("requests", "ドックと道具", "撮像依頼", "依頼台帳の一覧・編集・レイヤーへの書き出しとレイヤーからの取り込み。", "[r.name for r in api.requests.requests]",
          ["requests", "reload", "edit", "import_layer", "export_layer", "from_plan", "views"]),
    Entry("plan_files", "ドックと道具", "撮像計画ファイル出力", "依頼から撮像計画ファイルを作成。", "api.plan_files.run()", ["run", "plan", "write", "paths"]),
    Entry("schedule", "ドックと道具", "撮像予定", "日ごとの撮像計画（出力履歴）: システムの採否・要求外の計画。カレンダーで日を選択し、地図に表示。",
          "from datetime import date\napi.schedule.set_day(date.today())\n[(r.name, r.adoption) for r in api.schedule.rows]",
          ["rows", "set_day", "reload", "answer", "import_file", "to_layer"]),
    Entry("place_schedule", "ドックと道具", "地点ごとの撮像予定",
          "レイヤーの地物・クリックした地点ごとに、今後の撮像計画（出力履歴の計画と、依頼が計画される日）をタイムラインで表示。読み取り専用。",
          "dock = api.place_schedule\ndock.add_point(139.7, 35.6)\ndock.reload(lambda: print([(l.place.name, l.next and l.next.state) for l in dock.lanes]))",
          ["lanes", "add_point", "set_layer", "clear_points", "reload"]),
    Entry("image_enhance", "ドックと道具", "画像補正", "レイヤーの色調補正と着色。", 'api.image_enhance.enhance(layer, "satellite", bands=[4, 3, 2])',
          ["enhance", "pipeline", "set_pipeline", "apply", "colorize"]),
    Entry("shadow_height", "ドックと道具", "影から高さ", "影の長さと太陽の高さから高さを計測。", "api.shadow_height.set_sun(45, 180)",
          ["measurements", "measure", "set_sun", "set_time", "clear", "add_layer"]),
    Entry("sar_sim", "ドックと道具", "SAR シミュレーション",
          "建物と地形から、指定した向きの衛星が撮像する SAR 画像を計算し、反射の要素ごとのレイヤーで地図に表示。",
          "dock = api.sar_sim\ndock.set_look(35, 100, 'スクリプト')\ndock.use_place(139.6917, 35.6895)\ndock.run()",
          ["set_look", "use_layer", "use_opportunity", "use_place", "box", "look", "options", "run", "stop", "last_folder"]),
    Entry("coordinates", "ドックと道具", "座標・地名へ移動", "座標や地名を入力して地図を移動。", 'api.coordinates.jump("35.6, 139.7")', ["jump", "search", "go_to_place", "set_notation"]),
    Entry("shape_receiver", "ドックと道具", "外部からの図形の受信",
          "AutoMap・リンク・プログラムから 127.0.0.1 に送られた図形をレイヤー「受け取った図形」に追加して移動。"
          "show_link は同じパラメーター（geom・line・polygon・geojson・label・name・color・zoom）を直接表示。",
          'r = api.shape_receiver\nprint(r.listening, r.url, r.problem)\nr.show_link("geom=35.6812,139.7671&label=東京駅")',
          ["listening", "url", "port", "problem", "show_link"]),
    Entry("spectral", "ドックと道具", "スペクトル", "点・範囲のバンドの値。", "api.spectral.save_csv('/tmp/spectral.csv')",
          ["series", "labels", "add_point", "add_box", "csv_text", "save_csv", "clear"]),
    Entry("dashboard", "ドックと道具", "ダッシュボード", "レイヤーの集計と絞り込み。", "api.dashboard.click_value('船舶')\napi.dashboard.clear_filter()",
          ["figures", "categories", "click_value", "click_bin", "click_step", "set_heatmap", "clear_filter", "set_trend", "trends", "surge_regions"]),
    Entry("moving", "ドックと道具", "移動体（AIS・ADS-B）", "移動体のフィードと履歴。", "api.moving.go_live()", ["connect_feed", "open_history", "layers", "align_to_image", "go_live"]),
    Entry("events", "ドックと道具", "イベント", "イベントと画像・記録・依頼の紐付け。", "api.events.reload()", ["events", "links", "reload", "link_items", "choose", "export"]),
    Entry("references", "ドックと道具", "参考情報", "出典付きの参考情報（Esri。設定ファイルの referenceInfo）と、イベント・対象物・記録との紐付け。"
          "JSON からの取り込みは open_import(path)。",
          "for info in api.references.infos or []:\n    print(info.title, info.source, info.reliability)",
          ["infos", "reload", "choose", "save", "link", "show_for_items", "open_import"]),
    Entry("interests", "ドックと道具", "関心地域・地点", "自分の関心地点・関心地域（Esri。設定ファイルの interests）。book.items が一覧、book.over(フットプリント) が画像に入るもの。",
          "for item in api.interests.book.items or []:\n    print(item.name, item.kind, item.color)", ["book", "chosen", "choose", "save", "delete", "zoom"]),
    Entry("analysis", "ドックと道具", "データ分析", "Esri の表とプロジェクトのレイヤーを SQL で集計。保存した分析はプロセシングのツールとしても使用可能（algorithm_id）。",
          'a = api.analysis\na.load("モデル別")\na.set_value("model", "yolo")\na.run(lambda result: print(result.rows[:5]))',
          ["tables", "set_sql", "set_value", "run", "result", "save", "load", "add_layer", "csv_text", "algorithm_id", "open_processing"]),
    Entry("ai_results", "ドックと道具", "AI の結果", "観測記録ドックに表示する、画像の AI の結果の一覧と、観測記録への記録。", 'api.ai_results.load("IMG0")',
          ["load", "rows", "state", "selected_rows", "import_rows", "zoom_to", "review_queue", "reject_rows", "open_training"]),
    Entry("swipe", "ドックと道具", "スワイプ比較", "上のレイヤーをスワイプで比較。", "api.swipe.set_active(True)\napi.swipe.set_position(0.3)",
          ["set_active", "set_target", "set_position", "set_orientation"]),
    Entry("shift", "ドックと道具", "位置ずらし", "レイヤーの表示位置をメートル単位で移動（グループを選択した場合は配下の画像すべてを同じ量だけ移動。クイックパンシャープン中はパンクロも同時に移動）。", "api.shift.set_shift_metres(layer, 12, -3)", ["set_active", "set_shift_metres", "shift_metres", "reset"]),
    Entry("geo_fix", "ドックと道具", "クイック幾何補正", "アクティブな画像を地形（DEM）と目印の点で正しい位置に補正（ファイルは変更なし）。保存すると画像ごとに共有。", "api.geo_fix.set_active(True)", ["set_active", "take", "add_point", "undo", "save", "take_off"]),
    Entry("segment", "ドックと道具", "クリック抽出（AI）", "クリックした対象の輪郭を AI で抽出。", "api.segment.set_active(True)",
          ["set_active", "add_model_files", "click", "undo", "keep", "outlines"]),
    Entry("new_scratch_layer", "ドックと道具", "新規スクラッチレイヤー", "テンプレートから一時レイヤーを作成するダイアログ（create() で作成）。",
          'api.new_scratch_layer("目標・物体").create()'),

    # ---- 設定 ----
    Entry("config", "設定", "設定ファイル", "読み込んだ設定ファイル（PluginConfig）。", "[c.label for c in api.config.image_catalogs]"),
    Entry("problems", "設定", "設定ファイルの問題", "設定ファイルの読み込み時の問題（文字列の一覧）。", "api.problems"),
    Entry("reload_config", "設定", "設定ファイルの再読み込み", "設定ファイルを再読み込みし、各ドックに反映。", "api.reload_config()"),
    Entry("startup_times", "設定", "起動と先読みの所要時間", "起動の各段階（steps）と合計（total）、先読みした表ごと（reads）の秒数。"
          "同じ内容はログメッセージの「MIKAGE」タブにも表示。", 'api.startup_times["reads"]'),
    Entry("preload", "設定", "先読みの再実行", "設定ファイルの preload に指定した表を、バックグラウンドで再読み込み（衛星カタログ・撮像依頼など）。", "api.preload()"),

    # ---- プロセシング（plugin.api の外） ----
    Entry("processing:analysis", "プロセシング", "保存した分析のツール", "プロジェクトに保存した分析は「MIKAGE ▸ 保存した分析」のツール。"
          "ID は api.analysis.algorithm_id(名前)。:名前 の値は同じ名前の入力。Esri の表を読み込む分析は Python コンソールではなく処理ツールボックス・"
          "モデラー・バッチ処理から実行（通信はバックグラウンドのみ）。",
          'import processing\nprocessing.run(api.analysis.algorithm_id("港ごとの AI 件数"),\n               {"model": "yolo", "OUTPUT": "/tmp/ports.gpkg"})'),
    Entry("processing:tools", "プロセシング", "その他のツール", "パンシャープン・変化抽出・位置合わせ・分類・簡易オルソ・測地線・雲量・物体検出・学習なども"
          "「MIKAGE」のツール（ID は mikage:…、処理ツールボックスで確認）。",
          'import processing\nprocessing.algorithmHelp("mikage:cloud_cover")'),

    # ---- 式の関数 ----
    Entry("expression:records", "式の関数", "記録の件数・対象物", "フィールド計算機・ラベル・スタイル・式による選択で使用可能（グループ「MIKAGE」）。"
          "観測記録ドックが読み込んだ記録が対象。",
          "mikage_record_count(\"IMG_ID\", '船舶')\narray_to_string(mikage_object_names(\"IMG_ID\"), '、')\n"
          "mikage_last_seen(\"OBJ_ID\")\nmikage_last_activity(\"OBJ_ID\")"),
    Entry("expression:kinds", "式の関数", "種別の階層", "種別の 1 つの階層（1 が大分類、-1 が最も下）。", "mikage_kind_level(\"KIND\", 1)"),
    Entry("expression:places", "式の関数", "地名", "図形を含む地名（設定ファイルの namedAreas。起動時と 10 分ごとに読み込み）。",
          "mikage_place($geometry)\narray_to_string(mikage_places($geometry), '・')"),
]


def entry(name: str):
    return next((e for e in ENTRIES if e.name == name), None)
