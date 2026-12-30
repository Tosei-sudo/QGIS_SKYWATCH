# 構成と依存のきまり（モジュールの独立性）

機能が増えても 1 件の改修が 1 つの機能の中で済むように、機能ごとの部品を共通基盤の上に並べ、部品同士は決まった窓口だけでつなぐ。きまりはテストで守る（違反を増やすとテストが落ちる）。機能・画面・設定ファイルの書き方・Esri のテーブル定義は、この形にしたときに何も変えていない。

## 層

```
plugin.py ── features/<機能>.py（登録票） ── ui/ ── qgis_io/ ── core/
                         │                 └ ui/ports.py（窓口・通知）
                         └ plugin_api.py（plugin.api）
```

| 層 | 中身 | import してよいもの |
| --- | --- | --- |
| `core/` | 純 Python（QGIS・Qt なし）。機能ごとのパッケージ（`core/ai`・`catalog`・`enhance`・`obs`・`plan`・`request`・`training`）と共通基盤 | core だけ |
| `qgis_io/` | QGIS との出入り（通信・QgsTask・個人設定・レイヤー） | core |
| `ui/` | ドック・ダイアログ | qgis_io・core |
| `features/` | 機能の登録票（ドック・メニュー・右クリック・先読み・つなぎ） | ui・qgis_io・core（ほかの機能の登録票は不可） |
| `plugin.py` | 登録票を並べて起動・終了するだけ | すべて |

## きまり（`mikage/tests/architecture.py`）

| きまり | 内容 |
| --- | --- |
| R1 層の向き | 上の表のとおり。逆向きは禁止（違反 0） |
| R2 機能の窓口 | 機能パッケージの外からは `core/<機能>/api.py` だけを import する。`core/config.py` だけは、設定の項目を集めるために `core/<機能>/keys.py` も読む |
| R3 他オブジェクトの中に触らない | ui・features・plugin.py で `ほか._名前` を使わない（窓口か通知で頼む） |
| R4 共通基盤は機能を知らない | `KERNEL` のモジュールは KERNEL だけを import する（違反 0） |
| R5 依存を隠さない | 関数の中の import も含めて、機能をまたぐ循環を作らない（違反 0） |

いまある違反は台帳（`mikage/tests/architecture_baseline.json`）に載っていて、新しい違反はテストが落とす。直したら `MIKAGE_UPDATE_ARCHITECTURE=1 pytest mikage/tests/test_architecture.py` で台帳から外す（台帳は減らすだけ）。2026-12-28 時点の台帳: R2 3 件（はじめは 370）、R3 0 件（はじめは 11 モジュール 49 か所）、R4・R5 0 件（はじめは 4 件・1 件）。

台帳とは別に、相対 import（関数の中も）がプラグインのモジュールを指すことも確かめる（ファイルをフォルダに移して `..` がずれると、その関数が動くまで落ちないため）。

画面は `mikage/tests/test_qgis_screen_snapshot.py` が写し（`tests/snapshots/screen.json`: メニュー・ツールバー・ドックの名前と置き場と中の部品・右クリック・plugin.api・設定キー・個人設定のキー）と比べる。画面を変えたときだけ `MIKAGE_UPDATE_SNAPSHOT=1` で撮り直す。

### 1 か所に詰め込まない（`mikage/tests/complexity.py`）

| 見るもの | 上限 | 台帳（2026-12-28） |
| --- | --- | --- |
| 関数の分岐の数（if・for・while・except・and・or など） | 30 | 201 件（最大 62 `core.request.adoption:match_answers`。50 を超えるもの 26 件） |
| 関数の行数 | 200 | 0 件 |
| 1 つのクラスが持つ状態（`self.x = …`）の数。部分に分けたドックは合わせて 1 つ | 80 | 5 件（最大 97 `ImagingPlanDock`） |

いま上限を超えているものは台帳（`mikage/tests/complexity_baseline.json`）に数といっしょに載っている。新しく上限を超えるもの、台帳のものがさらに増えるものは `test_complexity.py` が落とす。減ったら `MIKAGE_UPDATE_COMPLEXITY=1 pytest mikage/tests/test_complexity.py` で台帳に反映する（関数をそのまま移した・名前を変えただけのときも同じ）。

長い関数を順に呼ぶ小さな関数に分けたときは、答えが変わらないことを `python3 scripts/compare_calls.py core.request.adoption:match_answers` のように確かめる。前の版でテストを流してその関数に渡るものを書き取り、値をいくつか変えた入力も作って、前の版と今のファイルの答え（返すもの・例外・引数に残る変更）を比べる。前の関数のどの行を通ったかも出る。画面や QGIS の要るものは `scripts/compare_versions`、取り込みは下の `scripts/compare_imports.py`。

### 起動で待たせない

QGIS の起動は、プラグインの約 700 モジュールを読み、ドックを作る間だけ待たされる。足すときは次を守る。

- 起動で読まないモジュールを増やす。長い表や正規表現、`dataclass` の多いモジュールで、使うのが決まった操作のときだけなら、その関数の中で import する（`core/analysis_plan.py`・`core/reference_import.py`・`core/text_request.py` がそう。起動で読まれていないことは `test_qgis_start.py` が見る）。QGIS のコンパイル済みモジュール（`qgis._3d` など）は関数の中で初めて読まない（`qgis_io/compiled.py`）
- ドックの部品を種類ごとに何度も探さない。`findChildren` は 1 回ごとに中の部品をすべて Python に渡す。探す種類を組にして 1 回で受け取る（`ui/feature_use.py` の `HEARD`、`ui/wheel_guard.py` の `GUARDED`）
- 速さを比べるときは、前後の版を別のプロセスで交互に 20 回ずつ動かし、中央値で見る。ほかの作業が動いていると、同じ版でも 1.0〜1.5 秒とゆれる

### まちがいの検査（ruff）

`ruff.toml` の検査を `test_ruff.py` が流す（`python3 -m ruff check`。使っていない import は `--fix` で外れる）。書き方の好みは見ない。見るのは、ない名前・使っていない import と変数・上書きされた定義など、動かすと困るものだけ。

## 機能の登録票（`mikage/features/`）

1 つのファイルが 1 つの機能（`Feature` の子クラス）。`plugin.FEATURES` がその並び。登録票はフックで本体に答える。

| フック | 答えるもの |
| --- | --- |
| `dock_specs()` | 自分のドック `{名前: DockSpec(タイトル, アイコン, 作り方)}`（置き場は `plugin.DOCK_GROUPS`、並びは `DOCK_ORDER`） |
| `connect()` | ドックができたあとのつなぎ（窓口・通知の受け取り） |
| `add_actions()` | メニューの項目（`self.entry(...)`） |
| `map_menu()` | 地図の右クリック `{文言: fn(x, y)}`（並びは `plugin.MAP_MENU`） |
| `text_operations()` | 「ミカゲと話す」の操作のうち自分のドックで行うもの `{操作のキー: fn(読み取り, 場所)}`（`core/text_command.OPERATIONS` のキー。中身は `ui/command_runs.py`。設定に要るものがないときは出さない） |
| `preload()` | 先読み `[(キー, 表示名, 始め方, いつも)]`（並びは `plugin.PRELOAD_ORDER`） |
| `COMMANDS` | `plugin.open_xxx()` などで呼べる名前（plugin.api・テスト・ヘルプのため） |
| `start` / `qgis_started` / `roles_changed` / `after_offline` / `unload` / `unload_after_docks` | 起動・担当の変更・オフラインからの復帰・終了 |

`mikage/tests/test_qgis_features.py` が、1 ファイル 1 機能、すべてのドック・右クリック・先読みに置き場があること、機能が他の機能のドックの名前を直接書かないことを確かめる。

## 窓口と通知（`mikage/ui/ports.py`）

機能が他の機能に頼むことは、小さな窓口（Protocol）を通す。担当で使えない機能の窓口は `None` を返す（いままでと同じ）。

| 窓口 | 中身 |
| --- | --- |
| `ports.observations()` | 観測記録（記録を開く・画像を記録する・通報済みの印など） |
| `ports.catalog()` | 画像カタログ（画像を一覧に出す・期間と範囲で探す・イベントの画像を出す） |
| `ports.requests()` | 撮像依頼（読んだか・読み直す・選ぶ・計画から依頼を作る） |
| `ports.satellites` | 衛星一覧（撮像計画の衛星カタログ） |
| `ports.events()` | イベント（「イベントに追加」） |
| `ports.notices()` | 新着画像の通知 |
| `ports.knowledge()` | [ナレッジ](features/knowledge.md)（分類の記事を開く・記録を実例に追加。記録フォーム・練習・記録の確認・分類体系の編集から） |

「変わった」の知らせは `PluginEvents`（Qt シグナル。例: `requests_changed`）。ドックの中の `_loaded` や部品を他の機能が見ることはしない。窓口の形は `test_qgis_features.py` がドックの実物と突き合わせる。

## 機能の公開窓口（`core/<機能>/api.py`）

機能パッケージの外（画面・qgis_io・他の機能・plugin.py）は `core/<機能>/api.py` から import する。パッケージの中は互いに直接 import してよい。中を並べ替えても外は壊れない。

窓口は名前の一覧を `if TYPE_CHECKING:` の import で書き、`__getattr__, __dir__ = lazy(__name__)`（`core/door.py`）で、使われた名前のモジュールだけをそのとき読む（窓口を import しただけでは中身を全部読まない。プラグインの起動が窓口のぶん遅くならないように）。名前を足すときはその import に足し、`__all__` にも書く。窓口の名前になるのは、この import のうち `__all__` にある名前だけで、そのときの読み方は Python がその import 文を実行するのと同じ（`from . import 部品` のようなサブモジュールやパッケージの属性も、相対・絶対の import も同じ物になる）。`__all__` にない名前は型チェック用のままで、実行時には取れない。読み込みの途中で起きた誤りは、「名前がない」ではなく、その誤りを原因にした ImportError になる。窓口自身のコードでは、この import の名前を実行時に使わない（ブロックは実行されないので NameError になる）。`test_doors.py` が、どの窓口の名前も import 文そのものと同じ物であること、一覧の名前がすべて取れること、窓口自身が使っていないことを確かめる。

## 共通基盤（`KERNEL`）

`core.esri`（EsriClient・Transport）、`core.util`、`core.time_zone`・`core.time_text`（日時）、`core.sql`（SQL の日時の書き方・`since_condition`）、`core.sources`（Esri の表の指定）、`core.shapes`（図形・`esri_rings`）、`core.listed_image`（一覧の画像）、`core.json_schema`（JSON Schema の確かめ）、`core.file_values`（ファイルに書く値の形）、`core.audit`・`core.edit_stamp`・`core.added_rows`（1 回の保存で 2 行になった行）・`core.offline`・`core.auth`・`core.gpkg`・`core.edition`（MIKAGE か MIKAGE 練習版か）、`core.server_clock`（サーバーの時計とこの PC の時計の差。応答の `Date` から）、`core.job_tools`（QGIS なしで動くツールの通信・サインイン・ロック・ログ・監査ログ・共通のオプション）、`core.job_runs`（そのツールの最後の実行の記録）ほか、`qgis_io.tasks`・`qgis_io.network`・`qgis_io.geometry`・`qgis_io.pinned_layers`（「一番上に固定」の下に置く位置）、`qgis_io.map_tools`（地図のツールの受け渡し: ツールを終えると利用者の元のツールに戻し、プラグインのほかのツールには戻さない）、`ui.fit` など。一覧は `architecture.py` の `KERNEL`。

二つの機能が使う小さな部品は、どちらかの機能に置かずに基盤へ移す（機能どうしの依存を一方向に保つため）。

QGIS なしで動くツール（`scheduled_follow.py`・`scheduled_tickets.py`・`scheduled_watch.py`・`import_observations.py`）は、設定ファイルを読む部品（`core/job_settings.py`）が `core/config.py`（すべての機能を知る）を読む。`core/config.py` からは観測記録の窓口へ戻る import がある（`core/ai_results.py` など）ので、観測記録の取り込みは機能の外の `core/observation_import_job.py` に置き、観測記録の部品は窓口（`core/obs/api.py` の `external_import`・`import_file` など）から使う（窓口に置くと循環になる）。定期照合（`core/request/follow_job.py`）は依頼の窓口へ戻る import がないので機能の中にある（チケットの定期処理 `core/tickets/ticket_job.py`・稼働の確認 `core/uptime/watch_job.py` も同じ）。いまの向きは ai → obs → (request, catalog, plan)、request → (catalog, plan)、catalog → plan。

## データ窓口（リポジトリ）

画面は Esri の読み書きを、保存先とクライアントを結んだリポジトリを通して行う。画面は処理を始めるときに `self.repository()` で作り、処理の中で使う。サインイン（トークン・認証設定）は通信の層（`qgis_io/network.py`・`core/sign_in.py`）が URL のドメインで付けるので、画面とリポジトリはトークンを扱わない。テストは画面に別のリポジトリを渡せる。

| リポジトリ | ファイル | 中身 |
| --- | --- | --- |
| `RequestRepository` | `core/request/repository.py` | 撮像依頼の台帳（読む・保存・一括変更・削除・グループ） |
| `ScheduleRepository` | 同上 | 撮像予定（出力履歴・撮像・年間上限・照合・ショットと画像の対応）と台帳 |
| `AssignmentRepository` | `core/obs/repository.py` | 分担（読む・取る・変える・手放す） |
| `AlertLogRepository` | 同上 | 通報記録（通報済み・書く・読む・消す・新着の確認） |

各メソッドは同じ名前の関数に三つを渡すだけで、SQL・TBL_ の名前・日時の書き方はその関数と基盤だけが知る。SQL の `TIMESTAMP '…'`・`DATE '…'` は `core/sql.py` だけが書く（`test_repositories.py` が他のモジュールの直書きを落とす）。

## 設定

- 設定ファイル: 項目は、使う機能が自分のモジュールで登録する（`core/setting.py`）。機能のモジュールに `～Keys` というクラスを置き、1 行に設定の名前・キー・読み方・既定を書く（機能パッケージは `core/<機能>/keys.py`）。`core/config.py` の `PluginConfig` は、そのクラスを並べて 1 つにしたもの

  ```python
  class TicketKeys:
      #: `tickets`: チケット管理の表。None ならタブもドックも出さない
      tickets: Optional[TicketSettings] = setting("tickets", tickets_settings_of)
  ```

  - 新しいキー: 機能のクラスに 1 行足す。新しい機能なら、クラスを `PluginConfig` の並びにも足す（忘れると `test_config_sections.py` が落とす）
  - 並び: 読む順（= 問題を知らせる順）は `ORDER`。そこにないキーは最後に読む。クラスの並びは「接続と表の点検」がサービスを調べる順
  - いくつかのキーを合わせて初めてわかる問題は `config.py` の `_looked_over` に並べる。中身は機能の側に置く
  - キーを持たない項目（`imageCatalogs` から分けた練習モードだけのカタログ `practice_catalogs`）は `DERIVED` に出る
  - 設定ビルダー（`tools/config_builder.html`）の画面も足し、`python3 -m mikage.tests.test_config_builder` で定数を書き直す。読み方が知らせる問題は、設定ビルダーの「確認」にも同じものを足し、例を `tests/data/config_builder_settings.json` に入れる（`test_the_check_tells_what_the_plugin_tells` が両方を比べる）
- 個人設定（QgsSettings）: 機能ごとのモジュール `qgis_io/prefs/<機能>.py`（画像・観測記録・撮像計画・地図・AI・撮像依頼）。読み書きは `qgis_io/qsettings.py` の `pref` / `set_pref`（キーは `mikage/<キー>`）。呼ぶ側は機能のモジュールを直接読む（`from ..qgis_io.prefs import images as image_prefs`）。`qgis_io/settings.py` は設定ファイルの場所・記録者・認証設定など、機能に属さないものだけ
- 版（`core/edition.py`、2026-11-26）: 同じコードから MIKAGE（`mikage`）と MIKAGE 練習版（`mikage_training`、`scripts/build_zip.py --training-only`、練習モードだけ）を作る。個人設定のキーの頭（`mikage/` か `mikage_training/`）とプロファイルの中のフォルダ（`qsettings.profile_folder`）は版ごとなので、モジュールは `QgsSettings()` や `qgisSettingsDirPath()` を直接使わず、`qgis_io/qsettings.py` の `value` / `set_value` / `remove` / `contains` / `pref` / `set_pref` / `profile_folder` に頭なしのキー・名前を渡す（`tests/test_edition.py` が確かめる。QGIS 自身のキーを変える `qgis_io/raster_speed.py` だけ例外）

## 大きなドックの部分

大きなドックは、担当ごとのファイルの部分に分ける。ドックのファイルに残るのは組み立て（`__init__`・`_build`。観測記録では、部品は各部分が作り、`_build` は順番だけ）・設定の読み直し・読み込みと実行の流れ。共通の小さな関数と定数は各フォルダの `common.py`。

- 観測記録: 部分は、自分の状態と部品を持つオブジェクト（`ui/obs_dock/part.py` の `Part`。2026-12-28）。自分のものは `self.x`、ドックのものは `self.dock.x`、ほかの部分のものは `self.dock.form_part.x` と、持ち主の名前で頼む。`_` で始まる名前はその部分の中だけ。ほかの機能・スクリプト・ショートカットが呼ぶものはドックの入口（`doors.py`、mikage-pen は `outside.py`）に置く
- 撮像計画・画像カタログ: 部分は mixin で、ドックの部品と状態（`self`）をそのまま使う

部分を足すときは、`Part` を継いだクラスを書き、`ObservationDock.__init__` で作る。部品は、その部分の `build_…` で作り、`ObservationDock._build` が画面の上から順に呼ぶ。`Part` はドックの中身より先に消えるので、消える途中の一覧や欄のシグナルは届かない。

| ドック | 部分のフォルダ | 部分 |
| --- | --- | --- |
| 観測記録 `observation_dock.py`（3,693 → 1,027 行） | `ui/obs_dock/` | 通報・画像・記録のしかた・地図での操作・入力欄・記録の操作・書き出しと連携・一覧・送信待ち・表示・表示範囲・地図の印・「管理」のタブほか、合わせて 24 |
| 撮像計画 `imaging_plan_dock.py`（1,906 → 803 行） | `ui/plan_dock/` | 衛星・目標・結果の一覧・雲量・ペアと再訪・通知と予定表・書き出し |
| 画像カタログ `catalog_dock.py`（1,684 → 492 行） | `ui/catalog_parts/` | 検索条件・検索と一覧・類似画像・選択と地図の表示・検索の範囲・保存した範囲・画像を開く・書き出しと受け渡し |

`test_dock_parts.py` が、すべての部分がドックに入り、同じ名前が二か所にないこと、観測記録ではほかの部分に頼む名前がすべてその部分にあることを確かめる。観測記録のテストは、部分の名前をドックの名前のまま（`dock.submit_button`・`dock._submit_key()`）書ける（`tests/obs_dock_names.py`。テストの中だけ）。テストで部分のモジュールの名前を差し替えるときは、その部分のモジュールを指す（例: `mikage.ui.plan_dock.clouds.get_bytes`）。

## 機能ごとの小さな組み立て（テスト）

`plugin.MikagePlugin(iface, features=(…))` は `FEATURES` の一部だけで起動する（`classFactory` はいつも全部）。ない機能のドック・メニュー・先読みは作らず、その窓口は `None`（担当で使えないときと同じ）。テストは `mikage/tests/feature_harness.py` の `small_plugin(iface, 機能…)` で、設定・担当（`Platform`）とその機能だけを起動する。

```python
from mikage.features.images import Images
from mikage.tests.feature_harness import small_plugin

p = small_plugin(iface, Images)       # 二つの機能のあいだを確かめるなら small_plugin(iface, Images, Observations)
p.initGui()
```

- 別のファイルの fixture を使うテストは、自分に要る機能を `PLUGIN_FEATURES = (…)`（全部なら `ALL`）で書き、fixture は `request=request` を渡す
- 全体を起動するのは、全体を確かめるテストだけ（メニュー・担当・レイアウト・画面の写し・ツールバー・ショートカット・先読み・監査・Esri の模擬サーバーなど 15 ファイル）
- `test_qgis_feature_harness.py` が、どの機能も一つだけで起動・担当の適用・終了でき、他の機能の窓口とコマンドがないことを確かめる
- 地図の大きさに頼るテストは、地図の大きさを固定する（まわりのドックの並びで変わるため）

## 取り込みの作り

取り込みの判定 5 本（分類体系・観測記録・外部判読・参考情報・共有の関心地域）は同じ流れで書く。

- 行の読み取り → 1 行ずつの判定 → 保存。判定は `_Planner` の `judge`（分類体系だけは `_Draft` に分類ごとに入れる）が、種別・場所・日時などの小さな段を順に呼ぶ
- 読んでいる途中の行は、取り込まない理由（`problems`）と注意（`warnings`）を持つ（`core/import_row.py` の `Said`）
- 判定の結果は `ImportRow` の子クラス。結果の言葉（`action`）は取り込みごとの今のまま、`comes_to`（新規・更新・削除・変更なし・飛ばす・エラー）・`written`（保存するか）・`reason`（理由）・`warnings`（注意）はどれも同じ形で読める
- 言葉を足したら `COMES_TO` にも足す（`test_import_row.py` が見る）

## 取り込みの答えを比べる

取り込みの判定 5 本（分類体系・観測記録・外部判読・参考情報・共有の関心地域。`mikage/tests/import_cases/`）は、種から作った入力と答えの組を持つ。答えは、ファイルの読み取り・行ごとの判定（新規・更新・変更なし・不可とその理由）・保存した中身の全部。

- `test_import_answers.py`: 種 0〜399 の答えを `snapshots/imports/` の控えと比べる。整理だけの改修では 1 件も変わらない
- `python3 scripts/compare_imports.py [前の版]`: 前の版と今のファイルに同じ入力を通し、違う答えの中身を出す（既定は origin/main と 2,000 件ずつ）。整理の PR には、この結果を書く
- 設定ファイルの読み方（`core/config.py`）も同じ道具で比べる（`--only settings`）。入力は、文書とテストにある設定の例を種から組み直し、値をいくつか壊したもの。答えは、読んだ設定と知らせる問題の全部（順番も）。こちらは控えを持たない（キーごとの読み方は `test_config*.py` が見る）
- 取り込みの動きを変える改修では、`MIKAGE_UPDATE_SNAPSHOT=1 python3 -m pytest mikage/tests/test_import_answers.py` で控えを書き直し、変わった答えを上の道具で見て、頼まれた変更だけかを確かめる
- 新しい列や判定を足したら、その入力を `import_cases/` に足す（種の答えがすべて変わるので、判定の変更とは別のコミットにする）

## 改修の手引き

- 機能を足す: `features/<機能>.py` に `Feature` の子クラスを書き、`plugin.FEATURES` に足す。ドックなら `DOCK_ORDER`・`DOCK_GROUPS` にも
- 他の機能のデータや操作を使う: その機能の窓口（`ui/ports.py`）か `core/<機能>/api.py` を使う。足りなければ窓口に足す（相手のドックの中を直接見ない）
- 「変わった」を知らせる: `PluginEvents` にシグナルを足して、受け取る側の登録票の `connect()` でつなぐ
- Esri の表を読み書きする: その機能のリポジトリにメソッドを足す（画面でクライアントと表を組まない）
- Esri の表・属性を足す・変える: 元は `tools/arcgis/mikage_schema.py` の 1 か所。直したら `python3 scripts/sync_tables.py` を実行する。次の 3 つが定義のとおりに書き直され、忘れるとテスト（`test_sync_tables.py`）が落とす
  - `docs/admin/esri-tables.md` の表（属性名・エイリアス・型・役割、「テーブルの一覧」「推奨のインデックス」の行）。「中身」の説明は手で書いたものを残し、新しい行は「（ここに書く）」で足す
  - `mikage/core/training/table_columns.py`（練習モードの表の列。`sample.py` が使う）
  - `tools/config_builder.html` の定数（属性名の既定。プラグインの既定から作り、既定と定義が同じことは `test_arcgis_tools.py` が見る）
- 説明: 機能ごとの `docs/features/*.md`、運用は `docs/admin/*.md`

## 残り

- R2 の台帳 3 件: `core.ai_results` → `core.obs` の 2 件と、`core.obs.handover` → `core.request.model`。窓口（api.py）に寄せると循環になるため残している
- 1,000 行を超えるドック（ダッシュボード 1,506 行・分析 1,174 行・イベント 1,101 行・撮像予定 1,096 行・撮像計画ファイル出力 1,073 行）は分けていない。同じ形（部分のフォルダ）で分けられる
