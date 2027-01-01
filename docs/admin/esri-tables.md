# Esri 側のテーブル定義

ArcGIS（SDE / Oracle）に作る表と属性、推奨のインデックス。（[README](../../README.md) から機能ごとに分けた説明。）

## Esri 側のテーブル定義

プラグインが読み書きする Esri のレイヤー・テーブルの一覧（RDBMS（エンタープライズ ジオデータベース）に作る前提）。属性名と役割の対応は各モジュールの既定（`DEFAULT_*_FIELDS`）と各項目の読み込み処理が元。プラグインは**属性名**（エイリアスではなく）で読み書きするので、エイリアスは表のとおりでなくてもよい。

この表のとおりにテーブルを作り、ポータルに公開して設定ファイルまで作るスクリプトが `tools/arcgis/` にある（ArcGIS Pro の Python で実行。手順は [docs/arcgis-setup.md](../arcgis-setup.md)）。何度実行してもよく、プラグインを新しくして属性が増えたら足りない属性だけ足す。

属性を消す・名前を変える・値の意味を変えるときは、先に統合データ分析のダッシュボードの一覧の「影響範囲」で、動かなくなるダッシュボードとパネルを確かめる（作成者へコメントで知らせることもできる。仕組みは [docs/features/analysis.md](../features/analysis.md#ダッシュボード)）。

ArcGIS Enterprise のダッシュボード（撮像計画・観測結果・地名）の構成案と、そのための読み取り専用のビュー（Oracle、`tools/arcgis/dashboard_views_oracle.sql`）は [docs/arcgis-dashboards.md](../arcgis-dashboards.md)。

### 命名の決まり

- テーブル・フィーチャクラスの名前は `TBL_` で始め、すべて大文字、語は `_` で区切る（`TBL_OBSERVATION`、`TBL_EVENT_LINK`）
- 属性名もすべて大文字・`_` 区切り（`IMAGE_ID`・`CREATED_AT`）。30 文字以内
- DBMS の予約語は属性名に使わない。ArcSDE（エンタープライズ ジオデータベース）が形状（ST_Geometry）の中身に使う名前 `FID`・`AREA`・`LEN`・`POINTS`・`NUMOFPTS`・`ENTITY`・`EMINX`・`EMINY`・`EMAXX`・`EMAXY`・`EMINZ`・`EMAXZ`・`MIN_MEASURE`・`MAX_MEASURE` も使わない。プラグインの既定の属性名もこれに従う（2026-11-08 に `MODE`（Oracle の予約語）を `SENSOR_MODE` に、`FILE`（Oracle・SQL Server の予約語）を `OUTPUT_FILE` に、2026-11-10 に通報の条件の `AREA`（ArcSDE の名前）を `GEOFENCE_NAME` に変えた。それより前に作ったレイヤーで新しい名前がなく古い名前だけがあれば、設定を変えなくても古い名前に読み書きする。`tools/arcgis/create_tables.py` は新しい名前の属性を足すとき古い属性の値を写す）
- 既定の属性名がない役割（画像カタログ・衛星カタログなど、設定ファイルの `fields` で必ず指定するもの）は、この決まりに従った推奨の名前を書いた。既にあるテーブルを使うなら、その属性名を `fields` に書けばよい
- テーブルの名前はプラグインからは見えない（設定ファイルにはサービスの URL `…/FeatureServer/n` を書く）。下の名前は推奨

### 型と共通の属性

| 型（表の書き方） | Esri の型 | ArcGIS Pro での名前 | 中身 |
| --- | --- | --- | --- |
| `String(n)` | `esriFieldTypeString`（長さ n） | テキスト | 文字列。長さを書いていないものは 255 |
| `Date` | `esriFieldTypeDate` | 日付 | 日時（UTC で保存。表示のタイムゾーンは[日時のタイムゾーン](operations.md#日時のタイムゾーンtimezonetimezones)） |
| `Double` | `esriFieldTypeDouble` | Double | 実数。Oracle では `NUMBER(38,8)`（精度 38・スケール 8）で作る。ArcGIS Pro の画面で足すときは精度とスケールを指定する（3.2〜3.6 の画面の既定は精度 7・スケール 1。[数値の桁数を広げる](../arcgis-setup.md#数値の桁数を広げる)） |
| `Integer` | `esriFieldTypeInteger` | Long | 整数 |
| `SmallInteger` | `esriFieldTypeSmallInteger` | Short | 0・1 の印など（`ACTIVE`・`PRESENT`・`MANUAL`） |

- `OBJECTID`（`esriFieldTypeOID`）と形状（`SHAPE`）は ArcGIS が作る。座標系は何でもよい（プラグインは WGS 84（4326）で送受信し、サーバーが変換する）
- 4000 を超える長さの文字列（分類体系の `SPECS`、引き継ぎメモの `TEXT` など）は、DBMS によっては CLOB などの大きな文字列の型になる（ArcGIS が作る）。日本語を入れるので、データベースの文字コードは Unicode（Oracle なら AL32UTF8 か各国語文字セットの NVARCHAR2）に
- **作成者・更新者の 4 属性**: プラグイン（と衛星・センサー編集ツール）が書き込むテーブル（下の表で「書き込み」のもの）にはすべて、次の 4 つを足しておくと、追加・更新のたびに入る（[作成者・更新者の記録](operations.md#作成者更新者の記録edittracking)、設定ファイルの `editTracking`。ない属性は書かない）。ArcGIS 自身の編集者トラッキング（`created_user` など）はサインインのアカウントで上書きするので、この 4 属性には使わない

| 属性名 | エイリアス | 型 | 中身 | 役割（`editTracking.fields`） |
| --- | --- | --- | --- | --- |
| `CREATED_DATE` | 作成日時 | `Date` | 追加した日時 | `createdAt` |
| `CREATED_USER` | 作成者 | `String(255)` | 追加した人（環境変数 `USERNAME`） | `createdBy` |
| `UPDATED_DATE` | 更新日時 | `Date` | 最後に更新した日時 | `updatedAt` |
| `UPDATED_USER` | 更新者 | `String(255)` | 最後に更新した人 | `updatedBy` |

### 識別符号

MIKAGE が管理するデータは、どの行も 1 つに決まる符号を持つ（2026-12-25 tsudo「ミカゲで管理するデータは全て識別符号があるべき」）。符号は一度付けたら変えず、消した行の符号は使い回さない。名前は変わることがあるので、ほかの表の行は名前ではなく符号で指す。

- **ID の属性**（`…_ID`）: ほかの表や人が指す行。多くは MIKAGE が行を足すときに付ける。次の表の ID は、データベースのシーケンスと属性ルールが番号を付けるので、ArcGIS Pro で足した行にも付く（`tools/arcgis/assign_ids.py`。手順は [docs/arcgis-setup.md](../arcgis-setup.md#識別符号を付ける)）。手で入れない

| 表 | 属性 | 番号 |
| --- | --- | --- |
| チーム | `TEAM_ID` | `TEAM-000001` |
| 年間撮像上限 | `QUOTA_ID` | `QUOTA-000001` |
| 結合ルール | `JOIN_RULE_ID` | `JR-000001` |
| ジオフェンス | `GEOFENCE_ID` | `GF-000001` |
| 通報の条件 | `ALERT_RULE_ID` | `ALERT-000001` |
| 備考の単語集 | `TERM_ID` | `TERM-000001` |
| 検出結果の転記先 | `DETECTION_ID` | `DET-000001` |
| 通報記録 | `REPORT_ID` | `RPT-000001` |
| 撮像依頼の出力履歴 | `HISTORY_ID` | `HIST-000001` |
| 引き継ぎメモ | `MEMO_ID` | `MEMO-000001` |
| 分担 | `ASSIGNMENT_ID` | `ASSIGN-000001` |
| 画像の幾何補正 | `CORRECTION_ID` | `CORR-000001` |
| 判読の練習の正解 | `ANSWER_ID` | `ANS-000001` |
| 判読の練習の結果 | `TRAINING_RESULT_ID` | `TRES-000001` |
| 建物の 3D | `BUILDING_3D_ID` | `B3D-000001` |
| チケット | `TICKET_NO`（人に見せる番号。行の符号は `TICKET_ID`） | `TKT-000001` |

- **グローバル ID**（`GLOBALID`）: ほかの表から指さない行（紐付け・明細・利用の記録）。ArcGIS が付け、書き換えられない。`TBL_FEATURE_USE`・`TBL_IMAGE_DONE`・`TBL_DASHBOARD_REVISION`・`TBL_EVENT_LINK`・`TBL_REFERENCE_LINK`・`TBL_BUILDING_AREA_LINK`・`TBL_OBS_PART`・`TBL_NAMED_AREA_LIST_ITEM`・`TBL_IMAGE_JOIN`・`TBL_QUOTA_SHARE`・`TBL_SATELLITE_ALIAS`・`TBL_PLACE_NAME` の 12 表。`create_tables.py` が足す。表の中身を別の表へ入れ直すと、標準の設定では付け直される。これらの行を指すことになったら、`…_ID` の属性を足す
- **国**は国コード（`COUNTRY_CODE`）、**利用者**はユーザー名（`USER_NAME`）がそのまま符号
- **衛星**の `SAT_ID`（`SAT-000001`）・**センサーモード**の `MODE_ID`（`MODE-000001`）も同じ仕組みの番号。モードごとに行を分けた衛星は、どの行も同じ `SAT_ID`

**名前の横の ID**: 名前でほかの表の行を指している属性の横には、指す行の ID の属性がある。

| 指すもの | ID の属性 | 横の名前 |
| --- | --- | --- |
| チーム | `TEAM_ID`（親チームは `PARENT_TEAM_ID`、担当チームは `OWNER_TEAM_ID`、主たるチームは `PRIMARY_TEAM_ID`、配分の記録は `FROM_TEAM_ID`・`TO_TEAM_ID`） | `REQUEST_GROUP` など |
| 年間撮像上限 | チームの配分とその記録の `QUOTA_ID` | `SENSOR`・`SENSOR_MODE` |
| 結合ルール | チームの `JOIN_RULE_IDS` | `JOIN_RULES` |
| ジオフェンス | 通報の条件の `GEOFENCE_ID` | `GEOFENCE_NAME` |
| 衛星 | 衛星名の対応表と障害情報の `SAT_ID` | `SAT_NAME`（NORAD 番号・シリーズ名で書いた行は ID が空で、書いてある名前で判定） |

- ID があれば ID で、空なら名前で判定する。ID が入っていれば、指す先の名前を変えても紐付けは切れない
- MIKAGE は、行を書くたびに名前から ID を引いて入れる。行を読むときは、名前を ID の指す行の今の名前に読み替える（読み替えは画面だけで、表の値は変えない）
- 名前の属性は、ArcGIS のダッシュボード・属性テーブルで人が読むために残す。「チーム…」「結合ルール…」で名前を変えると、台帳などの名前もそろえる。出力履歴・撮像の範囲・承認の記録・配分の記録は、書いたときの名前のまま残す（ID で同じチームと分かる）
- ID の属性や指す先の ID がない・空なら、これまで通り名前だけで動く
- ArcGIS Pro などで行のチームを直すときは、名前と ID の両方を直す（ID を空にして名前だけ直してもよい。次に MIKAGE で保存したときに ID が入る）。ID が前のチームのままだと、前のチームとして扱う

### テーブルの一覧

| 推奨の名前 | 形状 | 読み書き | 中身 | 設定ファイルの項目 |
| --- | --- | --- | --- | --- |
| [`TBL_IMAGE_CATALOG`](#tbl_image_catalog画像カタログ) | ポリゴン | 読み | 画像カタログ（フットプリント） | `imageCatalogs[].url` |
| [`TBL_SATELLITE`](#tbl_satellite衛星カタログ) | なし（テーブル） | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)。プラグインは読むだけ） | 衛星カタログ（TLE・諸元） | `satelliteCatalogs[].url` |
| [`TBL_SENSOR_MODE`](#tbl_sensor_modeセンサーモード) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)） | センサーの撮像モード | `sensorCatalogs[].url` |
| [`TBL_SATELLITE_ALIAS`](#tbl_satellite_alias衛星名の対応表) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)） | 衛星名の対応表 | `satelliteAliases.url` |
| [`TBL_IMAGING_REQUEST`](#tbl_imaging_request撮像依頼台帳) | ポリゴン | 書き込み | 撮像依頼台帳 | `requestStores[].url` |
| [`TBL_REQUEST_HISTORY`](#tbl_request_history撮像依頼の出力履歴) | ポリゴン（なしでも可） | 書き込み | 撮像依頼の日次出力の履歴・日ごとの撮像予定（採否・要求外） | `requestStores[].history` |
| [`TBL_OBSERVATION`](#tbl_observation観測記録) | ポイント | 書き込み | 観測記録 | `observationStores[].url` |
| [`TBL_OBSERVATION_AREA`](#tbl_observation_area不可範囲誤検出) | ポリゴン | 書き込み | 不可範囲・AI の誤検出 | `observationStores[].areas` |
| [`TBL_TAXONOMY`](#tbl_taxonomy分類体系) | なし | 書き込み | 共有の分類体系 | `observationStores[].taxonomyTable` |
| [`TBL_ALERT_RULE`](#tbl_alert_rule通報の条件) | なし | 読み | 通報の条件 | `alertReports.rules` |
| [`TBL_ALERT_GEOFENCE`](#tbl_alert_geofenceジオフェンス) | ポリゴン | 読み | ジオフェンス | `alertReports.geofences` |
| [`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン) | ポリゴン | 書き込み（「関心地域・地点」の「共有」。2026-11-24 から。それまでは読みだけ） | 地名・施設名の範囲と共有の関心地域 | `namedAreas`・`alertReports.namedAreas` |
| [`TBL_ALERT_LOG`](#tbl_alert_log通報記録) | なし | 書き込み | 通報した記録 | `alertReports.table` |
| [`TBL_ASSIGNMENT`](#tbl_assignment分担) | なし | 書き込み | 画像ごとの分担 | `assignments` |
| [`TBL_HANDOVER_MEMO`](#tbl_handover_memo引き継ぎメモ) | なし | 書き込み | 引き継ぎメモ | `handover.table` |
| [`TBL_EVENT`](#tbl_eventイベント) | ポリゴン（なしも可） | 書き込み | イベント（地震対応など） | `events.layer` |
| [`TBL_EVENT_LINK`](#tbl_event_linkイベントの紐付け) | なし | 書き込み | イベントと画像・記録・依頼の紐付け | `events.links` |
| [`TBL_AI_RESULT`](#tbl_ai_result外部-ai-の結果) | ポリゴンかポイント | 読み | 外部 AI の結果 | `aiResultSources[].url` |
| [`TBL_DETECTION`](#tbl_detection検出結果の転記先) | ポリゴンかポイント | 書き込み | プラグインの物体検出の転記先（観測記録ドックの AI の結果としても読む） | `detectionOutputs[].url` |
| [`TBL_PLACE_NAME`](#tbl_place_name地名検索) | ポイント（何でも可） | 読み | 地名検索（閉域） | `geocoders[]`（`type: "features"`） |
| [`TBL_COUNTRY`](#tbl_country国) | ポリゴン | 読み | 国（通報の国コード・国名） | `alertReports.countries` |
| [`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) | なし | 書き込み（「チーム…」。2026-11-23 から。それまでは読みだけ） | 撮像依頼のチームとメンバー（2026-11-11 に追加。レイヤー番号を変えないよう一覧の最後） | `requestStores[].groups` |
| [`TBL_REQUEST_SHOT`](#tbl_request_shot撮像の範囲) | ポリゴン | 書き込み | 書き出したファイルの 1 行ごとの撮像の範囲（まとめた依頼は書き出す四角。2026-11-11 に追加） | `requestStores[].shots` |
| [`TBL_IMAGING_QUOTA`](#tbl_imaging_quota年間撮像上限) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)。プラグインは読むだけ） | センサー・モードごとの年間撮像上限（2026-11-11 に追加） | `requestStores[].quotas` |
| [`TBL_INTEREST_POINT`](#tbl_interest_point関心地点) | ポイント | 書き込み | 個人の関心地点（2026-11-14 に追加） | `interests.points` |
| [`TBL_INTEREST_AREA`](#tbl_interest_area関心地域) | ポリゴン | 書き込み | 個人の関心地域（2026-11-14 に追加） | `interests.areas` |
| [`TBL_SATELLITE_OUTAGE`](#tbl_satellite_outage衛星の障害情報) | なし | 書き込み | 衛星・システムの障害情報（理由・期間・影響。2026-11-16 に追加、システムの受付停止・臨時の上限は 2026-11-24） | `satelliteOutages` |
| [`TBL_GLOSSARY`](#tbl_glossary備考の単語集) | なし | 読み | 観測記録の備考の単語集（候補と表記ゆれ。2026-11-17 に追加） | `glossary` |
| [`TBL_TRAINING_EXERCISE`](#tbl_training_exercise判読の練習の問題) | ポリゴン | 書き込み（判読の練習の指導者が「判読の練習の問題を作る…」で書く。ほかの人は読むだけ） | 判読の練習の組織の問題（範囲。2026-11-22 に追加） | `training.exercises.exercises` |
| [`TBL_TRAINING_ANSWER`](#tbl_training_answer判読の練習の正解) | ポイント | 書き込み（指導者が「判読の練習の問題を作る…」で書く。ほかの人は読むだけ） | 判読の練習の正解（1 つの対象物で 1 点） | `training.exercises.answers` |
| [`TBL_TRAINING_RESULT`](#tbl_training_result判読の練習の結果) | なし | 書き込み | 判読の練習の結果（提出 1 回で 1 行） | `training.exercises.results` |
| [`TBL_IMAGE_CORRECTION`](#tbl_image_correction画像の幾何補正) | なし | 書き込み | 画像ごとのクイック幾何補正（目印の点・地形の補正。2026-11-23 に追加） | `imageCorrections` |
| [`TBL_AREA_CATEGORY`](#tbl_area_category地域のカテゴリー) | なし | 書き込み（「関心地域・地点」の「共有」の「カテゴリー…」、メニュー「基礎情報 ▸ 地域・建物のカテゴリー…」） | 共有の関心地域のカテゴリー（木の形。2026-11-24 に追加） | `namedAreas.categories` |
| [`TBL_REQUEST_AREA_CHANGE`](#tbl_request_area_change依頼の範囲の変更記録) | ポリゴン | 書き込み（行を足すだけ） | 地域の形が変わって依頼の範囲を合わせた記録と、合わせる前の範囲（2026-11-24 に追加） | `requestStores[].areaChanges` |
| [`TBL_IMAGE_REVIEW`](#tbl_image_review画像の評価) | ポリゴン | 書き込み | 画像の評価（画像 × 地名ごとに 1 行。判読に使用できるか・雲量・理由。2026-11-24 に追加） | `imageReviews` |
| [`TBL_REFERENCE_INFO`](#tbl_reference_info参考情報) | ポイント | 書き込み（削除は作成者か管理者） | 出典つきの参考情報（発表・報道・通報など。場所と日時と出典・確度。2026-11-24 に追加） | `referenceInfo.layer` |
| [`TBL_REFERENCE_LINK`](#tbl_reference_link参考情報の紐付け) | なし | 書き込み | 参考情報とイベント・対象物・観測記録の紐付け（同じ組は 1 行） | `referenceInfo.links` |
| [`TBL_TAXONOMY_MEMBER`](#tbl_taxonomy_member分類の既知の個体) | なし | 書き込み | 分類体系の既知の個体の別名・個体の諸元・参考写真・備考（1 個体 1 行。2026-11-27 に追加） | `observationStores[].taxonomyTable.members` |
| [`TBL_FEATURE_USE`](#tbl_feature_use機能の使われ方) | なし | 書き込み（行を足すだけ。作成者・更新者の 4 属性は付けない） | 機能の使われ方（日・利用者の符号・機能・どこからごとの回数。2026-11-28 に追加） | `featureUse` |
| [`TBL_BUILDING_OPENING`](#tbl_building_opening開口部) | ライン（2 点） | 書き込み（計画担当と判読担当） | 見通しの口（扉・窓・軒下・すき間）の線・向き・高さ・開閉（2026-11-29 に追加） | `buildings.openings` |
| [`TBL_SIGHT_TARGET`](#tbl_sight_target見通しの対象) | ポイント | 書き込み（計画担当と判読担当） | 見通しで中を見たい点・高さ・見る口・遮蔽物（2026-11-29 に追加） | `sight.targets` |
| [`TBL_BUILDING`](#tbl_building建物台帳) | ポリゴン | 書き込み（計画担当と判読担当。外形も。取り込みスクリプトも） | 建物台帳: 1 棟 1 行の外形・名前・用途（カテゴリー）・状態・高さ・手で直した項目（2026-11-29 に追加） | `buildings` |
| [`TBL_BUILDING_3D`](#tbl_building_3d建物の-3d) | マルチパッチ | 書き込み（計画担当と判読担当が「立体の編集」で。ArcGIS Pro・OSM の取り込みも作る） | 建物の 3D（LOD1〜3。LOD3 の扉・窓は壁の穴。2026-11-29 に追加） | `buildings.threeD` |
| [`TBL_BUILDING_AREA_LINK`](#tbl_building_area_link建物と地名の紐付け) | なし | 書き込み（計画担当と判読担当がドック「建物」で。取り込みスクリプトも作る。2026-12-03 から） | 建物と地名・共有の関心地域（`TBL_NAMED_AREA`）の紐付け（1 棟 × 1 地域で 1 行。1 棟が複数の地域に入る。2026-11-29 に追加） | `buildings.areaLinks` |
| [`TBL_BUILDING_CHANGE`](#tbl_building_change建物の変更記録) | ポリゴン（外形を変えた行だけ） | 書き込み（行を足すだけ） | 建物台帳の変更記録（1 属性の変更 1 行。外形の変更は前の外形を形に持つ。2026-11-29 に追加） | `buildings.changes` |
| [`TBL_ORGANIZATION`](#tbl_organization組織台帳) | なし | 書き込み（全員） | 組織台帳: 相手方の組織（部隊・機関・企業など）を 1 組織 1 行で。上位の組織で木にする（2026-11-30 に追加） | `organizations` |
| [`TBL_ORG_LINK`](#tbl_org_link組織の紐付け) | なし | 書き込み（全員） | 組織と既知の個体・対象物・観測記録・地名・建物・イベント・参考情報の紐付け（関係・いつから・いつまで。2026-11-30 に追加） | `organizations.links` |
| [`TBL_OBS_PART`](#tbl_obs_part観測記録の可動部) | なし（テーブル） | 書き込み | 観測記録の可動部（ハッチ・ブームなど）の状態・角度・数値（1 記録の 1 可動部 1 行。2026-12-01 に追加、同日に作り直し） | `observationStores[].parts` |
| [`TBL_OBS_REVIEW`](#tbl_obs_review観測記録の確認) | なし（テーブル） | 書き込み（全員。確認するのは観測記録の担当） | 観測記録の確認の流れ: 画像 × 地域の確認の 1 件 1 行と、確認者・指摘（2026-12-05 に追加） | `observationStores[].reviews` |
| [`TBL_NAMED_AREA_LIST`](#tbl_named_area_list管理番号リスト) | なし（テーブル） | 書き込み（全員。画面「管理番号リスト」） | 地名・共有の関心地域の管理番号のリスト（1 リスト 1 行。公開範囲は全員・チーム・個人。画像カタログの範囲「管理番号リスト」。2026-12-04 に追加） | `namedAreas.lists` |
| [`TBL_NAMED_AREA_LIST_ITEM`](#tbl_named_area_list_item管理番号リストの中身) | なし（テーブル） | 書き込み（全員） | 管理番号リストの中身（1 リストの 1 管理番号 1 行、並び順つき） | `namedAreas.listItems` |
| [`TBL_REQUEST_APPROVAL`](#tbl_request_approval撮像依頼の承認の記録) | なし（テーブル） | 書き込み（行を足すだけ） | 撮像依頼の承認制: 申請・承認・差し戻し・却下などの 1 操作 1 行と、直した項目の前後（2026-12-05 に追加） | `requestStores[].approvals` |
| [`TBL_IMAGE_JOIN`](#tbl_image_join結合画像) | なし | 書き込み | 1 枚の画像として記録する分割シーンの組（結合画像。2026-12-09 に追加） | `imageJoins` |
| [`TBL_USERS`](#tbl_users利用者) | なし | 書き込み | 一人ひとりの行: 主たるチーム・記録者名（2026-12-09 に追加） | `users` |
| [`TBL_IMAGE_JOIN_RULE`](#tbl_image_join_rule結合ルール) | なし | 書き込み | 分割されたシーンを自動で結合画像にまとめるルール（2026-12-09 に追加） | `imageJoinRules` |
| [`TBL_DASHBOARD`](#tbl_dashboardダッシュボード) | なし | 書き込み | 統合データ分析のダッシュボード: パネルの並びと問い・見せ方（2026-12-17 に追加） | `dashboards` |
| [`TBL_IMAGE_DONE`](#tbl_image_done判読済み) | なし | 書き込み | 新着画像で自分が判読を終えた画像（1 人 1 画像 1 行。2026-12-18 に追加） | `imageDone` |
| [`TBL_QUOTA_SHARE`](#tbl_quota_shareチームの配分) | なし | 書き込み（統合データ分析のダッシュボードの部品「年間撮像上限」で MIKAGE が書く。撮像計画の担当） | 年間撮像上限の年ごとのチームの配分（上限 × 年 × チームで 1 行。2026-12-19 に追加） | `requestStores[].quotaShares` |
| [`TBL_QUOTA_SHARE_LOG`](#tbl_quota_share_log配分の記録) | なし | 書き込み（行を足すだけ） | チームの配分を設定した・移した記録（2026-12-19 に追加） | `requestStores[].quotaShareLog` |
| [`TBL_DASHBOARD_COMMENT`](#tbl_dashboard_commentダッシュボードのコメント) | なし | 書き込み（ダッシュボードを開ける人は全員） | 統合データ分析のダッシュボードのコメント・返信（1 コメント 1 行。2026-12-23 に追加） | `dashboardComments` |
| [`TBL_DASHBOARD_REVISION`](#tbl_dashboard_revisionダッシュボードの変更履歴) | なし | 書き込み | 統合データ分析のダッシュボードを保存するたびの版（1 版 1 行、新しい 25 版まで。2026-12-23 に追加） | `dashboardRevisions` |
| [`TBL_DASHBOARD_METRIC`](#tbl_dashboard_metricダッシュボードの共通の指標) | なし | 書き込み（担当「管理者」の人） | 統合データ分析のダッシュボードの共通の指標と、その元のデータ（保存ごとに 1 行。2026-12-23 に追加） | `dashboardMetrics` |
| [`TBL_DASHBOARD_EDITING`](#tbl_dashboard_editingダッシュボードの編集中の人) | なし | 書き込み | 統合データ分析のダッシュボードを今編集している人（編集中の画面 1 つに 1 行。編集をやめると消える。2026-12-23 に追加） | `dashboardEditing` |
| [`TBL_SATELLITE_MODE_LINK`](#tbl_satellite_mode_link衛星とモードの紐付け) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)。プラグインは読むだけ） | どの衛星がどのモードを持つか（1 行 1 組。2026-12-25 に追加） | `satelliteModes` |
| [`TBL_GROUND_STATION`](#tbl_ground_station地上局) | ポイント | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)。プラグインは読むだけ） | 衛星が画像を下ろす地上局（1 局 1 行。2026-12-25 に追加） | `groundStations` |
| [`TBL_GROUND_STATION_LINK`](#tbl_ground_station_link地上局の紐付け) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)） | 地上局に下ろせる衛星・システムと、受信にかかる分（2026-12-25 に追加） | `groundStations.links` |
| [`TBL_PROCESS_STEP`](#tbl_process_step処理の工程) | なし | 書き込み（[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)） | 受信から登録までの処理の工程（画像化処理・検疫など）の時間と稼働時間（2026-12-25 に追加） | `groundStations.steps` |
| [`TBL_TICKET_PROJECT`](#tbl_ticket_projectチケットのプロジェクト) | なし | 書き込み（作るのは全員。直すのはプロジェクトの管理者と開発者グループ） | チケットのプロジェクト: 作れる人・進める人・見られる人・管理者（1 プロジェクト 1 行。2026-12-27 に追加） | `tickets.projects` |
| [`TBL_TICKET_OPTION`](#tbl_ticket_optionチケットの状態種類部品) | なし | 書き込み（プロジェクトの管理者と開発者グループ） | プロジェクトごとの状態・種類・部品（1 つ 1 行。2026-12-27 に追加） | `tickets.options` |
| [`TBL_TICKET`](#tbl_ticketチケット) | なし | 書き込み（プロジェクトの「作れる人」「進める人」。「不具合・要望の連絡」からは全員） | チケット（1 件 1 行。添付ファイルもこの表に付く。2026-12-27 に追加） | `tickets.url` |
| [`TBL_TICKET_COMMENT`](#tbl_ticket_commentチケットのコメント) | なし | 書き込み（チケットを見られる人） | チケットのコメント（1 件 1 行。2026-12-27 に追加） | `tickets.comments` |
| [`TBL_TICKET_CHANGE`](#tbl_ticket_changeチケットの変更の記録) | なし | 書き込み（行を足すだけ） | チケットの変更の記録（1 操作 1 行。2026-12-27 に追加） | `tickets.changes` |
| [`TBL_TICKET_LINK`](#tbl_ticket_linkチケットのつながり) | なし | 書き込み | チケットどうしのつながりと、MIKAGE のデータへのリンク（2026-12-27 に追加） | `tickets.links` |
| [`TBL_TICKET_WATCH`](#tbl_ticket_watchチケットのウォッチ) | なし | 書き込み | チケットをウォッチする人と、どこまで読んだか（1 人 1 チケット 1 行。2026-12-27 に追加） | `tickets.watches` |
| [`TBL_TICKET_WORK`](#tbl_ticket_workチケットの作業時間) | なし | 書き込み（プロジェクトの「進める人」） | チケットの作業時間（1 回 1 行。2026-12-27 に追加） | `tickets.works` |
| [`TBL_TICKET_PLAN`](#tbl_ticket_planスプリントリリース) | なし | 書き込み（プロジェクトの「進める人」） | スプリントとリリース（1 つ 1 行。2026-12-27 に追加） | `tickets.plans` |
| [`TBL_TICKET_SETTING`](#tbl_ticket_settingチケットの設定) | なし | 書き込み（プロジェクトの管理者。保存した検索は全員） | チケットの設定: 目標の時間・自動化・承認・テンプレート・繰り返し・独自の項目・保存した検索（2026-12-27 に追加） | `tickets.settings` |
| [`TBL_NOTICE`](#tbl_notice通知) | なし | 書き込み（起票などをした人の MIKAGE が書く） | 汎用通知: 起票などの出来事を、人・チーム・開発者グループあてに 1 行ずつ（30 日で消える。2026-12-28 に追加） | `notices` |
| [`TBL_KNOWLEDGE`](#tbl_knowledgeナレッジの記事) | なし | 書き込み（見分け方・要領は全員、ルールは管理人） | ナレッジの記事（見分け方・判読の要領・分類のルール・運用のルール。1 記事 1 行、公開した中身だけ。2026-12-30 に追加） | `knowledge.url` |
| [`TBL_KNOWLEDGE_LINK`](#tbl_knowledge_linkナレッジの記事と分類) | なし | 書き込み | ナレッジの記事と、分類・個体のつながり（1 つ 1 行。2026-12-30 に追加） | `knowledge.links` |
| [`TBL_KNOWLEDGE_FIGURE`](#tbl_knowledge_figureナレッジの写真) | なし | 書き込み（行を足すだけ） | ナレッジの写真（1 枚 1 行、写真は行の添付。2026-12-30 に追加） | `knowledge.figures` |
| [`TBL_KNOWLEDGE_REVISION`](#tbl_knowledge_revisionナレッジの版) | なし | 書き込み | ナレッジの版と、下書き・承認待ち（2026-12-30 に追加） | `knowledge.revisions` |
| [`TBL_DATA_CHANGE`](#tbl_data_changeデータの変更の記録) | なし | 書き込み | データの変更の記録（分類の統合、名前の変更）。前の名前の読み替えにも使う（1 つの変更 1 行） | `dataChanges.url` |
| [`TBL_DATA_CHANGE_ITEM`](#tbl_data_change_itemデータの変更の中身) | なし | 書き込み | 書き換えたデータの前と後の値（「元に戻す」に使う。何百件かで 1 行） | `dataChanges.items` |

使う機能のテーブルだけあればよい（例えば観測記録だけなら `TBL_OBSERVATION`）。「読み」のテーブルはほかのシステムが作るものでもよく、属性名が違えば `fields` で合わせる。表の「必須」は、その属性がないとプラグインがそのテーブルを使わない（理由を出す）もの。ほかの属性は、なければその値を読み書きしない。

### 推奨のインデックス

プラグインが条件を付けて読む属性の属性インデックス。`tools/arcgis/create_tables.py` が下の表のとおりに張る（名前は `IX_<TBL_ を除いたテーブル名>_<属性>`、30 文字で切る）。既にあるテーブルにも、もう一度実行すれば足りないものだけ張る。手で作るなら ArcGIS Pro の「属性インデックスの追加」で。

利用者が多いほど効く。200 人規模では、画像を替えるたびの「ほかの人の変更」（`UPDATED_AT`）と、30 秒ごとの通報の新着（`REPORTED_AT`）がインデックスなしだとテーブル全体を読むことになる。2026-11-18 の点検で日時の 5 つ（下の表で「追加」）を、観測記録を全件読まないようにした作り直しで 4 つ（「作り直し」）を足した。観測記録は画像のまわり・期間・分類・名前で問い合わせるので、これがないと 1 回ごとにテーブル全体を読む。

| テーブル | 属性 | 使う問い合わせ |
| --- | --- | --- |
| `TBL_IMAGE_CATALOG` | `IMAGE_ID` | 画像 ID で画像を引く（記録・依頼から開く） |
| `TBL_IMAGE_CATALOG` | `REGISTERED_AT` | 新着画像、登録日での検索 |
| `TBL_IMAGE_CATALOG` | `ACQUIRED_AT` | 撮像日での検索（追加） |
| `TBL_SATELLITE` | `SAT_NAME` | 衛星名で引く |
| `TBL_SATELLITE` | `SAT_ID` | 衛星 ID で引く（モードの紐付け） |
| `TBL_SENSOR_MODE` | `MODE_ID` | モード ID で引く（モードの紐付け） |
| `TBL_SATELLITE_ALIAS` | `SAT_NAME` | 衛星名で引く |
| `TBL_IMAGING_REQUEST` | `REQ_ID` | 依頼 ID で引く・更新する |
| `TBL_IMAGING_REQUEST` | `NAMED_AREA_ID` | 地域から作った依頼（地域の形が直されたときに合わせる依頼） |
| `TBL_REQUEST_HISTORY` | `REQ_ID` | 依頼ごとの出力履歴 |
| `TBL_REQUEST_HISTORY` | `TARGET_DAY` | 対象日の範囲（出力履歴、年間上限の集計） |
| `TBL_REQUEST_HISTORY` | `TARGET_DATE` | 対象日での絞り込み（ダッシュボード） |
| `TBL_REQUEST_HISTORY` | `SHOT_ID` | 撮像の範囲との紐付け |
| `TBL_REQUEST_HISTORY` | `NAMED_AREA_ID` | 地域ごとの出力履歴（ダッシュボード） |
| `TBL_REQUEST_SHOT` | `SHOT_ID` | 撮像の範囲を ID で引く |
| `TBL_REQUEST_SHOT` | `TARGET_DAY` | 対象日の範囲 |
| `TBL_OBSERVATION` | `OBS_ID` | 保存前の確認、通報との照合 |
| `TBL_OBSERVATION` | `OBJECT_ID` | 対象物ごとの記録（継続・候補、ダッシュボード） |
| `TBL_OBSERVATION` | `IMAGE_ID` | 画像ごとの記録 |
| `TBL_OBSERVATION` | `NAMED_AREA_OBJECTID` | 地名ごとの集計（ダッシュボード） |
| `TBL_OBSERVATION` | `UPDATED_AT` | ほかの人の変更（画像を替えるたび。追加） |
| `TBL_OBSERVATION` | `CREATED_AT` | 自分の記録（記録日時の範囲。追加） |
| `TBL_OBSERVATION` | `IMAGE_TIME` | 画像のまわりの記録（撮像日時の前後）、期間での報告書・書き出し・通報（作り直し） |
| `TBL_OBSERVATION` | `OBJECT_NAME` | 個体（艦名・機番）の名前で引く（作り直し） |
| `TBL_OBSERVATION` | `KIND` | 分類ごとの記録（分類の名前の変更・削除、報告書。作り直し） |
| `TBL_OBSERVATION` | `BUILDING_ID` | 建物ごとの記録（ドック「建物」のタブ「観測記録」。追加） |
| `TBL_OBSERVATION` | `CLASS_ID` | 分類ごとの記録（分類 ID で。古い名前のままの記録も引く。追加） |
| `TBL_OBSERVATION` | `MEMBER_ID` | 個体ごとの記録（個体 ID で。ダッシュボード・SQL。追加） |
| `TBL_OBSERVATION_AREA` | `AREA_ID` | 保存前の確認 |
| `TBL_OBSERVATION_AREA` | `IMAGE_ID` | 画像ごとの不可範囲 |
| `TBL_OBSERVATION_AREA` | `UPDATED_AT` | ほかの人の変更（追加） |
| `TBL_OBSERVATION_AREA` | `IMAGE_TIME` | 期間での不可範囲（報告書。作り直し） |
| `TBL_NAMED_AREA` | `NAMED_AREA_ID` | 地名 ID で引く |
| `TBL_NAMED_AREA` | `CATEGORY_ID` | カテゴリーごとの地域（カテゴリーの ID を変えたとき） |
| `TBL_ALERT_LOG` | `OBS_ID` | 記録ごとの通報済み |
| `TBL_ALERT_LOG` | `REPORTED_AT` | 通報の新着（30 秒ごと）、期間での通報記録（追加） |
| `TBL_ASSIGNMENT` | `IMAGE_ID` | 画像ごとの分担（画像を開くたび） |
| `TBL_EVENT` | `EVENT_ID` | イベント ID で引く |
| `TBL_EVENT_LINK` | `EVENT_ID` | イベントの紐付け |
| `TBL_EVENT_LINK` | `ITEM_ID` | 記録・画像から見たイベント |
| `TBL_AI_RESULT` | `IMAGE_ID` | 画像ごとの結果 |
| `TBL_DETECTION` | `IMAGE_ID` | 画像ごとの検出結果 |
| `TBL_PLACE_NAME` | `PLACE_NAME` | 地名で引く（部分一致の検索には効かない） |
| `TBL_INTEREST_POINT` | `OWNER_USER` | 持ち主ごとの関心地点 |
| `TBL_INTEREST_AREA` | `OWNER_USER` | 持ち主ごとの関心地域 |
| `TBL_SATELLITE_OUTAGE` | `OUTAGE_ID` | 障害 ID で引く・更新する |
| `TBL_SATELLITE_OUTAGE` | `SAT_NAME` | 衛星ごとの障害 |
| `TBL_SATELLITE_OUTAGE` | `SYSTEM_NAME` | システムごとの障害 |
| `TBL_GLOSSARY` | `TERM` | 語で引く |
| `TBL_TRAINING_EXERCISE` | `EXERCISE_ID` | 問題 ID で引く |
| `TBL_TRAINING_ANSWER` | `EXERCISE_ID` | 問題ごとの正解 |
| `TBL_TRAINING_RESULT` | `USER_NAME` | 本人の結果（判読の練習を開くたび。試験は 1 回だけ） |
| `TBL_TRAINING_RESULT` | `EXERCISE_ID` | 問題ごとの結果（指導者の集計） |
| `TBL_IMAGE_CORRECTION` | `IMAGE_ID` | 画像ごとの幾何補正（画像を開くたび） |
| `TBL_AREA_CATEGORY` | `CATEGORY_ID` | カテゴリーを ID で引く・更新する |
| `TBL_REQUEST_AREA_CHANGE` | `REQ_ID` | 依頼ごとの範囲の変更記録 |
| `TBL_REQUEST_AREA_CHANGE` | `NAMED_AREA_ID` | 地域ごとの範囲の変更記録 |
| `TBL_IMAGE_REVIEW` | `REVIEW_ID` | 評価を ID で引く・書き直す |
| `TBL_IMAGE_REVIEW` | `IMAGE_ID` | 画像の評価（画像を開くたび、カタログの一覧、依頼の照合） |
| `TBL_IMAGE_REVIEW` | `NAMED_AREA_ID` | 地名ごとの評価（ダッシュボード） |
| `TBL_REFERENCE_INFO` | `INFO_ID` | 参考情報を ID で引く・更新する |
| `TBL_REFERENCE_INFO` | `INFO_TIME` | 期間の参考情報（ドックの一覧、画像の前後の日数） |
| `TBL_REFERENCE_INFO` | `NAMED_AREA_ID` | 地名ごとの参考情報（画像に写る地名の参考情報） |
| `TBL_REFERENCE_LINK` | `INFO_ID` | 参考情報の紐付け |
| `TBL_REFERENCE_LINK` | `ITEM_ID` | イベント・対象物・記録の参考情報 |
| `TBL_TAXONOMY_MEMBER` | `CLASS_PATH` | 分類ごとの個体（ダッシュボード・SQL） |
| `TBL_TAXONOMY_MEMBER` | `MEMBER_NAME` | 個体の名前で引く（ほかの人が同じ個体を足していないかの確認） |
| `TBL_TAXONOMY` | `CLASS_ID` | 分類 ID で引く（ダッシュボード・SQL で記録と結ぶ。追加） |
| `TBL_FEATURE_USE` | `USE_DATE` | 期間の使われ方（「機能の使われ方…」の集計） |
| `TBL_FEATURE_USE` | `SEND_ID` | 送ったかどうかの確認（答えが届かなかった送信だけ） |
| `TBL_BUILDING_OPENING` | `OPENING_ID` | 口を ID で引く・更新する（対象の口） |
| `TBL_BUILDING_OPENING` | `BUILDING_ID` | 建物ごとの口 |
| `TBL_SIGHT_TARGET` | `TARGET_ID` | 対象を ID で引く・更新する（依頼の備考の ID から） |
| `TBL_SIGHT_TARGET` | `OPENING_ID` | 口を消す前に、その口から見る対象を数える |
| `TBL_BUILDING` | `BUILDING_ID` | 建物を ID で引く（見通し・観測記録・変更記録から） |
| `TBL_BUILDING` | `CATEGORY_ID` | 用途ごとの建物（ダッシュボード・SQL） |
| `TBL_BUILDING_3D` | `BUILDING_ID` | 建物を ID で引く |
| `TBL_BUILDING_AREA_LINK` | `BUILDING_ID` | 点のまわりの建物の地名 |
| `TBL_BUILDING_AREA_LINK` | `NAMED_AREA_ID` | 地名ごとの建物（ダッシュボード・SQL） |
| `TBL_BUILDING_CHANGE` | `BUILDING_ID` | 建物ごとの変更記録（建物ドックの「履歴」） |
| `TBL_ORGANIZATION` | `ORG_ID` | 組織を ID で引く・更新する |
| `TBL_ORGANIZATION` | `PARENT_ID` | 下位の組織（ダッシュボード・SQL） |
| `TBL_ORG_LINK` | `ORG_ID` | 組織ごとの紐付け（ドック「組織」の「紐付いたもの」） |
| `TBL_ORG_LINK` | `ITEM_ID` | 項目の組織（個体・対象物・記録・地名・建物などの「組織」欄） |
| `TBL_OBS_PART` | `OBS_ID` | 記録の可動部を読む（記録を読むたび。記録と結ぶ） |
| `TBL_OBS_PART` | `PART_ID` | 可動部ごとの集計（ダッシュボード・SQL） |
| `TBL_OBS_REVIEW` | `REVIEW_ID` | 確認を ID で引く・更新する |
| `TBL_OBS_REVIEW` | `IMAGE_ID` | 画像の確認（同じ画像 × 地域の確認があるか） |
| `TBL_OBS_REVIEW` | `STATE` | 確認待ち・確認中の一覧（「記録の確認…」を開くたび） |
| `TBL_NAMED_AREA_LIST` | `LIST_ID` | リストを ID で引く・更新する |
| `TBL_NAMED_AREA_LIST` | `OWNER_USER` | 自分のリスト（個人）を読む |
| `TBL_NAMED_AREA_LIST_ITEM` | `LIST_ID` | リストの中身を読む・直す |
| `TBL_NAMED_AREA_LIST_ITEM` | `NAMED_AREA_ID` | 地名ごとのリスト（ダッシュボード・SQL） |
| `TBL_REQUEST_APPROVAL` | `REQ_ID` | 依頼ごとの承認の記録（依頼の入力画面・「依頼の承認…」を開くたび） |
| `TBL_REQUEST_APPROVAL` | `ACTED_AT` | 期間の承認の記録（ダッシュボード・SQL） |
| `TBL_IMAGE_JOIN` | `JOIN_ID` | 結合画像のシーンを引く・結合を解く |
| `TBL_IMAGE_JOIN` | `IMAGE_ID` | シーンの結合画像を引く（画像カタログの検索・画像を開くたび） |
| `TBL_USERS` | `USER_NAME` | 本人の行（起動のとき・主たるチームや記録者名を選んだとき） |
| `TBL_IMAGE_JOIN_RULE` | `RULE_NAME` | ルールを名前で引く |
| `TBL_DASHBOARD` | `DASHBOARD_ID` | ダッシュボードを開く・保存する（共有のリンクを開くたび） |
| `TBL_DASHBOARD` | `OWNER_USER` | 自分のダッシュボードの一覧 |
| `TBL_IMAGE_DONE` | `IMAGE_ID` | 新着画像のカードの判読済み（更新のたび） |
| `TBL_IMAGE_DONE` | `DONE_USER` | 自分の判読済み・判読の履歴 |
| `TBL_IMAGE_DONE` | `DONE_AT` | 判読の履歴（期間）・日ごとの件数（統合データ分析） |
| `TBL_QUOTA_SHARE` | `YEAR_START` | 年のチームの配分（撮像計画の計算・年間撮像上限の部品を開くたび） |
| `TBL_QUOTA_SHARE_LOG` | `YEAR_START` | 年の配分の記録（年間撮像上限の部品） |
| `TBL_DASHBOARD_COMMENT` | `DASHBOARD_ID` | ダッシュボードのコメント（開くたび） |
| `TBL_DASHBOARD_COMMENT` | `COMMENTED_AT` | 新しいコメント（ダッシュボードの部品「通知の流れ」） |
| `TBL_DASHBOARD_REVISION` | `DASHBOARD_ID` | ダッシュボードの変更履歴（履歴を開く・保存するたび） |
| `TBL_DASHBOARD_METRIC` | `METRIC_ID` | 共通の指標の変更履歴（履歴を開く・保存するたび） |
| `TBL_DASHBOARD_EDITING` | `DASHBOARD_ID` | ダッシュボードを編集中の人（編集の間、1 分ごと） |
| `TBL_SATELLITE_MODE_LINK` | `SAT_ID` | 衛星のモード |
| `TBL_SATELLITE_MODE_LINK` | `MODE_ID` | モードを使う衛星 |
| `TBL_GROUND_STATION` | `STATION_ID` | 地上局を ID で引く・更新する |
| `TBL_GROUND_STATION_LINK` | `STATION_ID` | 地上局ごとの衛星・システム |
| `TBL_GROUND_STATION_LINK` | `SAT_ID` | 衛星ごとの地上局 |
| `TBL_PROCESS_STEP` | `STEP_ID` | 工程を ID で引く・更新する |
| `TBL_TICKET_PROJECT` | `PROJECT_ID` | プロジェクトを ID で引く |
| `TBL_TICKET_OPTION` | `OPTION_ID` | 状態・種類・部品を ID で引く |
| `TBL_TICKET_OPTION` | `PROJECT_ID` | プロジェクトの選択肢を読む |
| `TBL_TICKET` | `TICKET_ID` | チケットを ID で引く |
| `TBL_TICKET` | `TICKET_NO` | 番号で探す、次の番号 |
| `TBL_TICKET` | `PROJECT_ID` | プロジェクトの一覧 |
| `TBL_TICKET` | `STATE_CLASS` | 未完了のチケット |
| `TBL_TICKET` | `ACTIVITY_AT` | 変わったチケットだけ読み直す |
| `TBL_TICKET` | `ERROR_KEY` | 同じエラーのチケット |
| `TBL_TICKET_COMMENT` | `COMMENT_ID` | コメントを ID で引く |
| `TBL_TICKET_COMMENT` | `TICKET_ID` | チケットのコメント |
| `TBL_TICKET_COMMENT` | `COMMENTED_AT` | 通知 |
| `TBL_TICKET_CHANGE` | `TICKET_ID` | チケットの履歴 |
| `TBL_TICKET_CHANGE` | `PROJECT_ID` | レポート |
| `TBL_TICKET_CHANGE` | `ACTED_AT` | 通知・レポート |
| `TBL_TICKET_LINK` | `LINK_ID` | つながりを ID で引く |
| `TBL_TICKET_LINK` | `TICKET_ID` | チケットのつながり |
| `TBL_TICKET_LINK` | `TO_TICKET_ID` | 相手から見たつながり |
| `TBL_TICKET_WATCH` | `TICKET_ID` | ウォッチしている人 |
| `TBL_TICKET_WATCH` | `USER_NAME` | 自分がウォッチしているチケット |
| `TBL_TICKET_WORK` | `TICKET_ID` | チケットの作業時間 |
| `TBL_TICKET_WORK` | `PROJECT_ID` | レポート |
| `TBL_TICKET_PLAN` | `PLAN_ID` | 計画を ID で引く |
| `TBL_TICKET_PLAN` | `PROJECT_ID` | プロジェクトの計画 |
| `TBL_TICKET_SETTING` | `SETTING_ID` | 設定を ID で引く |
| `TBL_TICKET_SETTING` | `PROJECT_ID` | プロジェクトの設定 |
| `TBL_NOTICE` | `TARGET_ID` | 自分・自分のチーム・自分のグループあての通知（15 分ごと） |
| `TBL_NOTICE` | `NOTICED_AT` | 直近 30 日の通知・古い通知を消す |
| `TBL_KNOWLEDGE` | `KNOWLEDGE_ID` | 記事を ID で引く |
| `TBL_KNOWLEDGE_LINK` | `KNOWLEDGE_ID` | 記事のつながり |
| `TBL_KNOWLEDGE_FIGURE` | `FIGURE_ID` | 写真を ID で引く |
| `TBL_KNOWLEDGE_FIGURE` | `KNOWLEDGE_ID` | 記事の写真 |
| `TBL_KNOWLEDGE_REVISION` | `REVISION_ID` | 版を ID で引く |
| `TBL_KNOWLEDGE_REVISION` | `KNOWLEDGE_ID` | 記事の版 |
| `TBL_KNOWLEDGE_REVISION` | `STATE` | 下書き・承認待ちの一覧 |
| `TBL_DATA_CHANGE` | `CHANGE_ID` | 変更を ID で引く |
| `TBL_DATA_CHANGE` | `STATE` | 途中の変更、前の名前 |
| `TBL_DATA_CHANGE_ITEM` | `ITEM_ID` | 中身を ID で引く |
| `TBL_DATA_CHANGE_ITEM` | `CHANGE_ID` | 変更の中身 |

ほかに:

- **空間インデックス**: 形状のあるテーブル（画像カタログ、観測記録、不可範囲、地名のポリゴンなど）には ArcGIS がフィーチャクラスを作るときに張る。範囲での問い合わせ（カタログの範囲検索など）はこれを使う
- **記録者の大文字・小文字を区別しない検索**（任意）: 「自分の記録」は `UPPER(OBSERVER)` で比べる。記録日時を付けずに全期間を見ることが多いなら、Oracle で関数インデックスを作る（ArcGIS の「属性インデックスの追加」では作れない）

  ```sql
  CREATE INDEX IX_OBSERVATION_UPPER_OBSERVER ON TBL_OBSERVATION (UPPER(OBSERVER));
  ```

- **統計情報**: まとめて取り込んだ後や、件数が大きく増えた後は統計情報を更新する（ArcGIS Pro の「データセットの分析」、Oracle なら `DBMS_STATS.GATHER_TABLE_STATS`）。古いままだと、インデックスがあっても使われないことがある
- **ダッシュボードのビュー**は問い合わせのたびに全件を集計する。閲覧する人が多いならマテリアライズド ビューに（[docs/arcgis-dashboards.md](../arcgis-dashboards.md)）

### `TBL_IMAGE_CATALOG`（画像カタログ）

フットプリントのポリゴン（1 画像 = 1 フィーチャ）。`imageCatalogs[].fields` で役割ごとに属性名を指定する（既定なし）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID。観測記録・撮像依頼の撮像済みの確認・AI 結果が使う | `id` |
| `ACQUIRED_AT` | 撮像日時 | `Date` | 撮像日時 | `acquired` |
| `REGISTERED_AT` | 登録日時 | `Date` | カタログに登録した日時（新着の通知） | `registered` |
| `SYSTEM_REGISTERED_AT` | システム登録日時 | `Date` | 元のシステムに登録した日時 | `systemRegistered` |
| `SENSOR` | センサー | `String(255)` | 衛星・センサー名（衛星カタログの名前か[対応表](../features/plan.md#衛星名の対応表satellitealiases)の別名と照合） | `sensor` |
| `OFF_NADIR` | オフナディア角 | `Double` | 撮像の角度（度）。種類は `angleKind`（`offNadir`・`incidence`・`elevation`） | `angle` |
| `SAT_AZIMUTH` | 衛星方位角 | `Double` | 地上から見た衛星の方位角（度） | `azimuth` |
| `FILE_PATH` | ファイルパス | `String(1000)` | 画像（かフォルダ）のパス。**必須**（`source` のどれか 1 つ以上） | `source` |
| `COG_URL` | 画像URL | `String(1000)` | 画像の URL（COG など）。`source` は配列で複数書け、先に書いたものから使う | `source` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | その画像の機密区分（設定 `classification` の `levels` の[符号](operations.md#区分の符号と日本語英語の名前)か名前、または[対比表](operations.md#外部の画像カタログの対比表)で振り分ける値。[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。連携元が入れ、MIKAGE は読むだけ。空ならこの表の区分。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | その画像の情報の種類（設定 `classification` の `categories` の符号か名前。いくつかは `,` で区切る。[レベルと情報の種類](operations.md#レベルと情報の種類)）。空なら種類なし。MIKAGE は読むだけ。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_SATELLITE`（衛星カタログ）

1 衛星 1 行（モードごとに行を分けてもよい）。`satelliteCatalogs[].fields` で指定（既定なし）。数の属性が空なら `defaults`、それもなければプラグインの既定。センサーモード・別名といっしょに [衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)で直せる。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SAT_NAME` | 衛星名 | `String(255)` | 衛星名（なければ TLE の名前） | `name` |
| `NORAD_ID` | NORAD番号 | `String(64)` | 衛星の ID（なければ衛星名） | `id` |
| `TLE_LINE1` | TLE1行目 | `String(255)` | TLE の 1 行目。**必須**（`TLE_LINE1`＋`TLE_LINE2` か `tle` のどちらか） | `tle1` |
| `TLE_LINE2` | TLE2行目 | `String(255)` | TLE の 2 行目 | `tle2` |
| （`TLE`） | TLE | `String(1000)` | 2 行（か名前つき 3 行）をまとめて 1 属性に持つとき | `tle` |
| `MAX_OFF_NADIR` | 最大オフナディア角 | `Double` | 向けられる角度の上限（度、既定 30） | `maxOffNadir` |
| `MIN_OFF_NADIR` | 最小オフナディア角 | `Double` | 角度の下限（度、既定 0。SAR の近距離側など） | `minOffNadir` |
| `SWATH` | 観測幅 | `Double` | 観測幅（`swathUnit` の単位、既定 km。既定 10） | `swath` |
| `SCENE_LENGTH` | シーン長 | `Double` | 1 シーンの長さ（`swath` と同じ単位。空なら観測幅と同じ） | `length` |
| `LOOK_SIDE` | 観測方向 | `String(16)` | `右`・`左`・`両方`（`right`・`R` なども可） | `lookSide` |
| `SENSOR_TYPE` | センサー種別 | `String(64)` | `光学`・`SAR`・`IR` など。設定の `satelliteKinds` の名前と同じか `match`（SAR はカタログの `sarPattern` も）に当たる種別、どれにも当たらなければ光学 | `kind` |
| `SCENES_PER_PASS` | 1パスのシーン数 | `Integer` | 1 回のパスで撮れるシーン数（既定 1） | `scenesPerPass` |
| `MIN_INTERVAL_MIN` | 最小撮像間隔 | `Double` | 撮像と撮像の間隔の下限（分、既定 0） | `minInterval` |
| `MAX_PER_DAY` | 1日の上限 | `Integer` | 1 日の撮像数の上限（0 で制限なし） | `maxPerDay` |
| `SHOTS_PER_PASS` | 1パスの撮像回数 | `Integer` | 1 回のパス（同じ軌道方向の半周）で撮れる回数の上限（空・0 で制限なし。撮像間隔だけで離す） | `shotsPerPass` |
| `SERIES` | シリーズ | `String(255)` | 衛星シリーズ（空なら名前の末尾の番号を除いたもの） | `series` |
| `LEAD_TIME_H` | 発注リードタイム | `Double` | 撮像の何時間前までに発注するか（時間、既定 0） | `leadTime` |
| `MIN_SUN_ELEVATION` | 太陽高度の下限 | `Double` | 日中のみ撮る種別（既定では光学）の衛星が撮れる、対象の場所の太陽高度の下限（度、−18〜90。薄明でも撮れる衛星は負の値）。空なら共通の値（撮像計画ドックの「太陽高度（以上）」、毎日の撮像計画ファイル出力・上限シミュレーションは 10°）。SAR・IR など夜も撮る種別には効かない | `minSunElevation` |
| `MAX_SQUINT` | 前後の傾きの上限 | `Double` | 視線を真横（進行方向に垂直な面）から前後に振れる角度の上限（度、0〜60。SAR のスクイント角、光学の前後方向の傾き）。空・0 なら真横だけ（今までどおり）。撮像計画は真横で条件に合わないときだけ振り、毎日の撮像計画ファイル出力・上限シミュレーションは撮像間隔に当たる撮像を振ってずらす | `maxSquint` |
| `SENSOR` | センサー | `String(255)` | 使うセンサー（`TBL_SENSOR_MODE` の `SENSOR`） | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | この行のモード（モードごとに行を分けるとき） | `mode` |
| `RESOLUTION_M` | 分解能 | `Double` | 分解能（m） | `resolution` |
| `SAT_SYSTEM` | 衛星システム | `String(255)` | 発注するシステム（`requestExports` の `system`） | `system` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 衛星の機密区分（`classification` の `levels` の[符号](operations.md#区分の符号と日本語英語の名前)。符号のない区分は名前）。[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)で選ぶ。衛星パス・撮像計画の画面と書き出しだけに効き、画像と観測記録は継がない（[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。空ならこの表の区分。無くても動く（2026-12-24 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 衛星の情報の種類（`categories` の符号。符号のない種類は名前。`,` 区切り）。無くても動く（2026-12-24 に追加） | `securityCategory` |
| `SAT_ID` | 衛星ID | `String(64)` | 変わらない衛星の番号（`SAT-000001`）。TLE のない衛星にも付け、名前や NORAD 番号を変えても同じ。モードごとに行を分けた衛星はどの行も同じ値。[まとめて振るスクリプト](../arcgis-setup.md#衛星とモードの-id-を振る)と編集ツールが入れる。無くても動く（[紐付けの表](#tbl_satellite_mode_link衛星とモードの紐付け)を使うときに要る。2026-12-25 に追加） | `satId` |

### `TBL_SENSOR_MODE`（センサーモード）

1 センサー・モード 1 行。空の値は衛星の値を使う。`sensorCatalogs[].fields` で指定（既定なし）。どの衛星がこのモードを使うかは、衛星に[紐付けの行](#tbl_satellite_mode_link衛星とモードの紐付け)があればその行、なければ `SENSOR` の名前で決まる。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SENSOR` | センサー | `String(255)` | センサー名。**必須** | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | モード名（ストリップマップ・スポットライトなど） | `mode` |
| `SENSOR_TYPE` | センサー種別 | `String(64)` | `光学`・`SAR`・`IR` など（衛星の `SENSOR_TYPE` と同じ読み方。空なら衛星の種別） | `kind` |
| `MAX_OFF_NADIR` | 最大オフナディア角 | `Double` | 角度の上限（度） | `maxOffNadir` |
| `MIN_OFF_NADIR` | 最小オフナディア角 | `Double` | 角度の下限（度） | `minOffNadir` |
| `SWATH` | 観測幅 | `Double` | 観測幅（`swathUnit`） | `swath` |
| `SCENE_LENGTH` | シーン長 | `Double` | 1 シーンの長さ | `length` |
| `LOOK_SIDE` | 観測方向 | `String(16)` | `右`・`左`・`両方` | `lookSide` |
| `SCENES_PER_PASS` | 1パスのシーン数 | `Integer` | 1 パスのシーン数 | `scenesPerPass` |
| `MIN_INTERVAL_MIN` | 最小撮像間隔 | `Double` | 撮像間隔の下限（分） | `minInterval` |
| `MAX_PER_DAY` | 1日の上限 | `Integer` | 1 日の上限 | `maxPerDay` |
| `SHOTS_PER_PASS` | 1パスの撮像回数 | `Integer` | 1 パスの撮像回数の上限 | `shotsPerPass` |
| `LEAD_TIME_H` | 発注リードタイム | `Double` | 発注の期限（時間前） | `leadTime` |
| `MIN_SUN_ELEVATION` | 太陽高度の下限 | `Double` | 太陽高度の下限（度、−18〜90） | `minSunElevation` |
| `MAX_SQUINT` | 前後の傾きの上限 | `Double` | 前後の傾きの上限（度、0〜60。空なら衛星の値） | `maxSquint` |
| `RESOLUTION_M` | 分解能 | `Double` | 分解能（m） | `resolution` |
| `IS_DEFAULT` | 既定モード | `SmallInteger` | そのセンサーのふだんのモードなら 1（`はい`・`true` などの文字も可） | `primary` |
| `MODE_ID` | モードID | `String(64)` | 変わらないモードの番号（`MODE-000001`）。1 行に 1 つ。入れ方は衛星の `SAT_ID` と同じ。無くても動く（2026-12-25 に追加） | `modeId` |

### `TBL_SATELLITE_ALIAS`（衛星名の対応表）

1 行に 1 つ（かカンマ区切りで複数）の別名。`satelliteAliases.fields` で指定（`satellite`・`alias` は必須。`satId` は書かなければ `SAT_ID`）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SAT_NAME` | 衛星名 | `String(255)` | 衛星カタログの名前か ID。**必須** | `satellite` |
| `SAT_ID` | 衛星ID | `String(64)` | `SAT_NAME` の衛星の `SAT_ID`（[識別符号](#識別符号)。あれば名前より優先）。衛星の名前を変えても別名は切れない | `satId` |
| `ALIAS` | 別名 | `String(1000)` | 画像カタログでの名前（`WV03, WV3`）。**必須** | `alias` |
| `SENSOR_TYPE` | 種別 | `String(64)` | その名前の画像の種別（`光学`・`IR` など、[`satelliteKinds`](../features/plan.md#衛星の種別satellitekinds) の名前）。[光学と IR の両方を積む衛星](../features/plan.md#光学と-ir-の両方を積む衛星)で、画像の名前ごとに書く。空なら衛星カタログの種別 | `kind` |

### `TBL_IMAGING_REQUEST`（撮像依頼台帳）

依頼の範囲のポリゴン（1 依頼 = 1 フィーチャ。点の依頼も正方形にして `SHAPE_KIND` に `点`）。`requestStores[].fields`（既定は下の名前）。値の詳しい意味は [docs/imaging-requests.md](../imaging-requests.md) の「4. 依頼台帳」。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `REQ_ID` | 依頼ID | `String(64)` | 依頼の ID（UUID）。**必須** | `id` |
| `REQ_NAME` | 名称 | `String(255)` | 依頼の名前 | `name` |
| `MANAGEMENT_NO` | 管理番号 | `String(255)` | 依頼の管理番号（文字列。システム向けファイルの項目 `managementNo`） | `managementNo` |
| `IDENTIFICATION_NO` | 識別番号 | `String(255)` | 依頼の識別番号（文字列。項目 `identificationNo`） | `identificationNo` |
| `REQUEST_GROUP` | チーム | `String(255)` | チームの名前（[`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `GROUP_NAME`。空はチームなし。項目 `group`） | `group` |
| `TEAM_ID` | チームID | `String(64)` | `REQUEST_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `groupId` |
| `CATEGORY` | 区分 | `String(16)` | `定点`・`臨時` | `category` |
| `ACHIEVE` | 達成条件 | `String(16)` | `毎回`・`期間内1回` | `achieve` |
| `START_AT` | 開始 | `Date` | 期間の始まり | `start` |
| `END_AT` | 終了 | `Date` | 期間の終わり | `end` |
| `REPEAT` | 繰り返し | `String(64)` | `毎日`・`曜日:月水金`・`間隔:3` | `repeat` |
| `STATUS` | 状態 | `String(16)` | `有効`・`停止`・`完了` | `status` |
| `PRIORITY` | 優先度 | `Integer` | 1〜1000（小さいほど高い） | `priority` |
| `BOOST` | 繰り上げ量 | `Integer` | 未撮像のときの繰り上げ（100 単位） | `boost` |
| `KIND` | 種別 | `String(16)` | `任意` か衛星の種別（`satelliteKinds` の名前。既定 `光学`・`SAR`・`IR`） | `kind` |
| `SERIES` | 衛星シリーズ | `String(1000)` | シリーズ（カンマ区切り。空なら問わない） | `series` |
| `SATELLITES` | 衛星 | `String(1000)` | 個別に指定する衛星（カンマ区切り） | `satellites` |
| `SENSOR_MODES` | センサーモード | `String(1000)` | センサー・モード（カンマ区切り） | `modes` |
| `OFF_NADIR_MIN` | オフナディア角下限 | `Double` | 度 | `offNadirMin` |
| `OFF_NADIR_MAX` | オフナディア角上限 | `Double` | 度 | `offNadirMax` |
| `INCIDENCE_MIN` | 入射角下限 | `Double` | 度 | `incidenceMin` |
| `INCIDENCE_MAX` | 入射角上限 | `Double` | 度 | `incidenceMax` |
| `LOOK_SIDE` | 観測方向 | `String(16)` | `任意`・`右`・`左` | `lookSide` |
| `ORBIT_DIR` | 軌道方向 | `String(16)` | `任意`・`昇交`・`降交` | `orbitDir` |
| `RESOLUTION_MAX` | 分解能 | `Double` | これより細かい分解能（m） | `resolution` |
| `TIME_OF_DAY` | 時間帯 | `String(16)` | `任意`・`昼`・`夜`・`時刻`（`時刻` は下の 2 つの時刻の間だけ撮る） | `timeOfDay` |
| `TIME_FROM` | 時刻（から） | `String(5)` | 時間帯 `時刻` の始まり（日本時間、`10:00`）。無くても動く（依頼のフォームで時間帯の「時刻」が選べない） | `timeFrom` |
| `TIME_TO` | 時刻（まで） | `String(5)` | 時間帯 `時刻` の終わり（日本時間、`14:00`。始まりより前なら日をまたぐ `22:00`〜`02:00`）。無くても動く | `timeTo` |
| `CLOUD_NO_GO` | 実施しない雲量 | `Integer` | この雲量（%）以上なら実施しない（光学） | `cloudNoGo` |
| `TIMES_MIN` | 1日の回数下限 | `Integer` | 1 日にこの回数撮れたらその日は達成（別々のパスで。空なら 1）。無くても動く | `timesMin` |
| `TIMES_MAX` | 1日の回数上限 | `Integer` | 空いた枠があればこの回数まで出す（空なら下限と同じ）。無くても動く | `timesMax` |
| `TIMES_GAP` | 回の間隔 | `Double` | 同じ日の回と回の最短の間隔（時間。空なら 1）。無くても動く | `timesGap` |
| `SYSTEMS` | 優先システム | `String(1000)` | 優先するシステムの順（カンマ区切り） | `systems` |
| `SHAPE_KIND` | 範囲の種類 | `String(16)` | `範囲`・`点` | `shapeKind` |
| `NAMED_AREA_ID` | 地域の管理番号 | `String(255)` | 依頼を作った組織の地域（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン) の `NAMED_AREA_ID`）。地域から作らなかった依頼は空。無くても動く（地域とのつながりが残らない） | `namedAreaId` |
| `AREA_FOLLOW` | 地域の形に合わせる | `SmallInteger` | 1 なら地域の形が直されたとき依頼の範囲も合わせる（0・空は合わせない。範囲を手で変えると 0 になる）。無くても動く | `areaFollow` |
| `REQUESTER` | 依頼者 | `String(255)` | 依頼者 | `requester` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |
| `CREATED_AT` | 登録日時 | `Date` | 登録した日時 | `created` |
| `UPDATED_AT` | 更新日時 | `Date` | 更新した日時 | `updated` |
| `APPROVED_BY` | 承認者 | `String(255)` | 撮像依頼の承認制で依頼を承認したまとめ役のユーザー名（2026-12-05 に追加）。空は承認していない（申請中など）か、承認制の前からある依頼。無くても動く（承認者が残らない） | `approvedBy` |
| `APPROVED_AT` | 承認日時 | `Date` | 承認した日時（2026-12-05 に追加） | `approvedAt` |

`STATUS` は `有効`・`停止`・`完了` と、撮像依頼の承認制（2026-12-05）の `申請中`・`差し戻し`・`却下`。撮像計画ファイルに出るのは `有効` だけ。まとめ役（`TBL_REQUEST_GROUP` の `COORDINATOR_GROUP`・`COORDINATORS`）のいるグループの依頼は、まとめ役が承認するまで `申請中`。

### `TBL_REQUEST_HISTORY`（撮像依頼の出力履歴）

日次出力の 1 依頼・1 日 1 行（1 日に何回も撮る依頼は 1 回 1 行、広い範囲を衛星で分担した依頼はショットごとに 1 行で範囲はそのショットの部分）と、システムが依頼なしで計画したもの（要求外）の 1 計画 1 行。その日の撮像予定（「撮像予定」ドック・ダッシュボード）はこの表の対象日の行。ポリゴン（依頼の範囲、要求外は結果ファイルか手で描いた範囲）。形状なしのテーブルでもよい（範囲は残らず、ドックは台帳の範囲で描く。`create_tables.py` は既にある表の形状を変えないので、ポリゴンにするなら作り直す）。`requestStores[].historyFields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `HISTORY_ID` | 履歴ID | `String(64)` | 出力履歴の行の ID（出力 1 回の ID は `RUN_ID`）（`HIST-000001`。[識別符号](#識別符号)） |  |
| `RUN_ID` | 出力ID | `String(64)` | 出力 1 回の ID | `runId` |
| `RUN_DATE` | 出力日時 | `Date` | 出力した日時 | `runDate` |
| `TARGET_DAY` | 対象日 | `String(16)` | 対象の日（`2026-11-08`）。**必須** | `day` |
| `TARGET_DATE` | 対象日（日付） | `Date` | 対象の日の日本時間 0 時（ダッシュボードの日付の絞り込み・グラフ用） | `targetDate` |
| `REQ_ID` | 依頼ID | `String(64)` | 台帳の `REQ_ID`（要求外は空のことがある）。**必須** | `requestId` |
| `REQ_NAME` | 名称 | `String(255)` | 出力したときの依頼の名称（要求外は計画の名称） | `name` |
| `MANAGEMENT_NO` | 管理番号 | `String(255)` | 出力したときの管理番号 | `managementNo` |
| `REQUESTER` | 依頼者 | `String(255)` | 出力したときの依頼者 | `requester` |
| `REQUEST_GROUP` | チーム | `String(255)` | 出力したときのチーム（ダッシュボード・撮像予定ドックの絞り込み用。要求外は名前の依頼のグループ） | `group` |
| `TEAM_ID` | チームID | `String(64)` | `REQUEST_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `groupId` |
| `SYSTEM` | システム | `String(255)` | 出力した衛星システム（見送りは空。システムごとに書き出したときは、そのシステム） | `system` |
| `SATELLITE` | 衛星 | `String(255)` | 割り当てた衛星 | `satellite` |
| `PRIORITY_OUT` | 出力優先度 | `String(64)` | システムに渡した優先度（`High` など） | `priority` |
| `CLOUD` | 雲量予報 | `Double` | 出力時の雲量予報（%） | `cloud` |
| `SCENES` | シーン数 | `Integer` | 見積もったシーン数（まとめた撮像は、その行になった依頼に全部。同乗した依頼は 0） | `scenes` |
| `RESULT` | 結果 | `String(64)` | `採用`（出力した）・`見送り`・`要求外`（システムが依頼なしで計画したもの） | `result` |
| `REASON` | 理由 | `String(1000)` | 見送り・警告の理由 | `reason` |
| `OUTPUT_FILE` | 出力ファイル | `String(1000)` | 書き出したファイル | `file` |
| `CAPTURED` | 撮像結果 | `String(16)` | `未判定`・`撮像済み`・`未撮像` | `captured` |
| `IMAGE_ID` | 画像ID | `String(255)` | 撮像済みにした画像の ID | `imageId` |
| `BOOST_DONE` | 繰り上げ済み | `Integer` | 繰り上げを済ませた量 | `boostDone` |
| `ADOPTION` | 採否 | `String(16)` | システムの採否: `採用`・`不採用`・`不明`（出力した依頼。分からないまま、画像が入れば `採用`）。要求外は `採用`、見送りは空 | `adoption` |
| `ADOPTION_REASON` | 採否の理由 | `String(1000)` | 不採用の理由・要求外のメモ（結果ファイルか手入力） | `adoptionReason` |
| `PLANNED_AT` | 撮像予定日時 | `Date` | システムの撮像予定の日時（結果ファイルか手入力） | `plannedAt` |
| `EXTERNAL_ID` | システム側の番号 | `String(255)` | システムが付けた番号 | `externalId` |
| `ADOPTION_SOURCE` | 採否の入力元 | `String(1000)` | 結果ファイルの名前・`手入力`・`画像の入着` | `adoptionSource` |
| `MERGED_INTO` | まとめ先の依頼ID | `String(255)` | ほかの依頼と 1 回の撮像にまとめて出力したとき、ファイルでその行になった依頼の `REQ_ID`（自分の行で出したものは空）。システムの採否はまとめた依頼すべてに付く。無くても動く | `mergedInto` |
| `SHOT_ID` | 撮像ID | `String(64)` | その依頼を撮る撮像（[`TBL_REQUEST_SHOT`](#tbl_request_shot撮像の範囲) の `SHOT_ID`。まとめた依頼は同じ値）。軌道を使わずに詰めた依頼・見送りは空。無くても動く | `shotId` |
| `OCCURRENCE` | その日の回 | `Integer` | 1 日に何回も撮る依頼（`TIMES_MIN`・`TIMES_MAX`）の何回目か（1, 2 …。1 回の依頼は 1）。無くても動く（何回も撮る依頼は回の区別が残らない） | `occurrence` |
| `LINK_ID` | 外部連携ID | `String(32)` | 出力した行の短い ID（既定 12 文字の英数字。システムごとに `linkIdLength`・`linkIdChars`）。ファイルの項目 `linkId` で渡し、結果ファイルの `linkId` の列でこの行と照合する。同じ依頼・同じ日・同じシステム・同じ回なら書き出し直しても同じ値。見送りは空。無くても動く（ID では照合できない） | `linkId` |
| `PART_NO` | 分担の番号 | `Integer` | 1 ショットに収まらない広い範囲をその日の衛星で分けて撮るとき（分担）の何番目のショットか（1, 2 …）。行の範囲はそのショットが撮る部分。範囲をまるごと出した行は空。無くても動く（分担の行の区別が残らず、照合は依頼の範囲で見る） | `part` |
| `NAMED_AREA_ID` | 地域の管理番号 | `String(255)` | 出力したときの依頼の地域（台帳の `NAMED_AREA_ID`。ダッシュボードで地域ごとに見る。要求外は空）。無くても動く | `namedAreaId` |

### `TBL_OBSERVATION`（観測記録）

記録の位置のポイント（1 記録 = 1 フィーチャ）。`observationStores[].fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `OBS_ID` | 記録ID | `String(64)` | 記録の ID（UUID）。**必須** | `id` |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID（カタログの画像 ID か、ファイル名） | `imageId` |
| `IMAGE_NAME` | 画像名 | `String(255)` | 画像の名前（カタログの画像は画像 ID、ほかはファイル名。ファイルなしで手入力した画像は入れた名前） | `imageName` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 画像の撮像日時 | `imageTime` |
| `OBJECT_ID` | モノID | `String(64)` | 対象物（同じ船・機体など）の ID（UUID）。**必須** | `objectId` |
| `OBJECT_NAME` | モノの名前 | `String(255)` | 船名・機番など | `objectName` |
| `KIND` | 種別 | `String(1000)` | 分類のパス（`船舶 > 貨物船 > コンテナ船`） | `kind` |
| `ACTIVITY` | 活動 | `String(255)` | 停泊・航行など | `activity` |
| `PRESENT` | 在不在 | `SmallInteger` | 在 1・消失 0（不可の記録は空） | `present` |
| `NOTE` | 備考 | `String(4000)` | 備考（人が書く欄。AI の結果から取り込んだ記録はその結果の備考だけ。出どころは下の AI の列に入り、備考には書かない） | `note` |
| `LENGTH_M` | 長さ | `Double` | 長さ（m、2 点以上で測ったとき） | `length` |
| `HEADING` | 向き | `Double` | 向き（度、北から時計回り） | `heading` |
| `WIDTH_M` | 幅 | `Double` | 幅（m、3・4 点で測ったとき） | `width` |
| `PIXEL_X` | 画素X | `Double` | 記録の点の、画像ファイルの左上からの画素位置（右へ、全解像度、小数あり）。記録したとき・位置を直したときに画像が開いていれば入る。位置ずらしした画像でも元のファイルの画素。画像の外ならマイナスや幅より大きい値。座標系のない画像は、地図に見えているとおりプロジェクトの座標系の値とみなして求める。±999,999 以上は画像としてあり得ないので入れない（理由は「MIKAGE」のログ、2026-12-24）。AI 学習で枠をこの画素に置く。無くても動く | `pixelX` |
| `PIXEL_Y` | 画素Y | `Double` | 同じく下へ数えた画素位置 | `pixelY` |
| `IMAGE_FILE` | 画像ファイル | `String(255)` | その画素位置のファイル（フォルダのレコードの画像はフォルダ内のパス、ほかはファイル名） | `imageFile` |
| `SATELLITE` | 衛星名 | `String(255)` | 画像を撮った衛星（センサー）。カタログの画像はカタログの「センサー」、カタログ外の画像はメタデータ・ファイル名から、分からなければ手入力（[衛星名](../features/observations.md#観測記録)）。書き方は画像カタログにそろえる。以前の記録は空。無くても動く（2026-11-20 に追加） | `satellite` |
| `QUANTITY` | 数量 | `Integer` | その記録 1 件が表す対象物の数（駐車場の車両 30 台を 1 点で記録したときの 30。[数量](../features/observations.md#数量まとめて-1-件で記録)）。2 以上のときだけ入り、空は 1（1 つずつの記録と以前の記録）。消失・不可の記録は空。台数などの集計は件数でなく数量の合計（空は 1）で。無くても動く（入力欄の「数量」が出ない。2026-11-24 に追加） | `quantity` |
| `BUILDING_ID` | 建物ID | `String(64)` | 記録のある建物（[`TBL_BUILDING`](#tbl_building建物台帳) の `BUILDING_ID`）。点を置いたとき、その点を外形に含む建物が入る（解体済みは除く）。入力欄の「建物」で近くの建物に替える・外すこともできる（格納庫の前の機体など）。建物の外の記録と以前の記録は空。無くても動く（入力欄の「建物」が出ない。2026-11-29 に追加） | `buildingId` |
| `CLASS_ID` | 分類ID | `String(64)` | 記録の種別の分類の ID（[`TBL_TAXONOMY`](#tbl_taxonomy分類体系) の `CLASS_ID`）。保存するたびに種別から入る。分類の名前を変えても同じなので、分類と記録を結ぶキー。種別が分類体系にない記録（自由に書いた種別）は空。以前の記録は空のまま（ツール [`class_ids.py`](../arcgis-setup.md#既存の記録に分類-id-を入れる) か「記録の種別をそろえる…」で入る）。無くても動く（2026-12-01 に追加） | `classId` |
| `MEMBER_ID` | 個体ID | `String(64)` | 対象物の名前が既知の個体（[`TBL_TAXONOMY_MEMBER`](#tbl_taxonomy_member分類の既知の個体) の `MEMBER_ID`）の名前か別名と同じとき、その個体の ID。種別の分類（とその上下）の個体で 1 つに決まるときだけ入る。対象物の名前は書き換えない。個体の名前を変えても ID は残る。無くても動く（2026-12-01 に追加） | `memberId` |
| `READ_KIND` | 判読の種別 | `String(255)` | その画像で見えたまま記録した種別（判読）。`KIND` は対象物の同定で、あとで分かればその対象物のすべての記録で書き換わるが、`READ_KIND` は記録のフォーム・一括編集で直したときだけ変わる。空なら `KIND` と同じとみなす（まとめて入れるなら [既存の記録を確認済みにする](../arcgis-setup.md#既存の記録を確認済みにする)）。AI 学習データはこちらを使う（[判読と同定](../features/observations.md#判読と同定あとから分かった種別)）。無くても動く（2026-12-05 に追加） | `readKind` |
| `REVIEW_STATE` | 確認の状態 | `String(20)` | 記録の確認の状態（[確認の流れ](../features/observations.md#確認の流れ)）: `作業中`（担当が完了していない）・`確認待ち`・`差し戻し`・`確認済み`。空は確認の流れを入れる前の記録で、確認済みとみなす（値を入れるなら [既存の記録を確認済みにする](../arcgis-setup.md#既存の記録を確認済みにする)）。状態だけを書き、更新者名・修正日時は変えない。`reviews` を書かなければ使わない。無くても動く（2026-12-05 に追加） | `reviewState` |
| `KIND_CANDIDATES` | 候補の種別 | `String(2000)` | 「A か B」と判読した記録の候補（[候補の種別](../features/observations.md#候補の種別a-か-b-か分からないとき)）。JSON の配列 `[{"kind": "船舶 > 護衛艦 > あさぎり型", "classId": "…"}, …]`（個体は `member`・`memberId` も）。`KIND`・`READ_KIND` は候補の共通の上位。同定・統合で種別（か個体）が決まると空にする（消した候補は監査ログの同定の行に残る）。1 つの種別で判読した記録と以前の記録は空。ダッシュボードでは `VW_OBS_CANDIDATE` で 1 候補 1 行に開く。無くても動く（入力欄に候補の行が出ない。2026-12-10 に追加） | `candidates` |
| `CONFIDENCE` | 確度 | `String(64)` | 確定・推定・不明など | `confidence` |
| `OBSERVER` | 記録者 | `String(255)` | 記録した人 | `recordedBy` |
| `UPDATED_BY` | 更新者名 | `String(255)` | 最後に直した人（記録者と同じ名前の欄） | `updatedBy` |
| `CREATED_AT` | 記録日時 | `Date` | 記録した日時 | `created` |
| `UPDATED_AT` | 修正日時 | `Date` | 最後に直した日時（ほかの人の変更との食い違いの確認にも使う） | `updated` |
| `DELETED_AT` | 削除日時 | `Date` | 削除した日時（`softDelete`。空なら有効。この属性がなければ完全に消す） | `deleted` |
| `UNSEEN_REASON` | 不可の理由 | `String(40)` | 雲・霞などで見えなかったときの理由（「不可」の記録。このとき `PRESENT` は空）。見えた記録は空。無ければ「不可」は使えない（2026-11-19 に追加） | `unseen` |
| `NAMED_AREA_OBJECTID` | 地名のOBJECTID | `Integer` | 記録の点を含む地名（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）の `OBJECTID`。エンタープライズ ジオデータベースの**属性ルール**で入れる（例は [docs/arcgis-setup.md](../arcgis-setup.md#属性ルール記録の地名の-objectid)）。プラグインは書かない（記録を直して保存しても、送るのはほかの属性だけなので値はそのまま）。地名の形を直したあとの入れ直しは、設定 `rerunRulesOnAreaChange` でプラグインが記録を値を変えずに更新してルールを動かす（[地域を直したときに記録のルールを動かす](../arcgis-setup.md#地域を直したときに記録のルールを動かす)）。データ分析で観測記録と地名を結ぶキー。無くても動く | `namedAreaObjectId` |
| `SOURCE` | 出どころ | `String(20)` | AI の結果から取り込んだ記録の出どころ。`AI検出`（プラグイン・ビューアの物体検出、転記した検出結果、似たものを探す）か `外部AI`（`aiResultSources`）。ほかの判読システムから取り込んだ記録は `外部判読`（[観測記録の取り込みファイル](../observation-import/README.md)、2026-12-03 から）。人が記録したものは空。記録を人が直しても変わらない（2026-11-27 に追加。以下の AI の列も同じ） | `aiSource` |
| `AI_LAYER` | AI結果のレイヤー | `String(255)` | 取り込んだ結果のある表・レイヤー: 転記先（`detectionOutputs`）・外部 AI（`aiResultSources`）の `label`、転記していない検出結果は検出レイヤーの名前。`外部判読` の記録はその判読システムの名前（取り込みファイルの `system`） | `aiLayer` |
| `AI_RESULT_ID` | AI結果ID | `String(64)` | その表での結果の ID（外部 AI は `fields.id` の属性、なければ `OBJECTID`。転記先は `OBJECTID`。検出レイヤーは地物 ID で、転記するとその記録は転記先の `OBJECTID` に付け替わる）。`AI_LAYER` と 2 つで AI のどの行かが決まり、二重取り込みもこの 2 つで防ぐ。`外部判読` の記録はその判読システムでの記録の ID（取り込みファイルの `id`。記録 ID `OBS_ID` もこの 2 つから決まる） | `aiResultId` |
| `AI_SCORE` | AI確信度 | `Double` | その結果の確信度（0〜1） | `aiScore` |
| `AI_MODEL` | AIモデル | `String(255)` | 検出したモデル（似たものを探すは「見本照合」） | `aiModel` |
| `AI_DETECTED_AT` | AI検出日時 | `Date` | 検出した日時 | `aiDetectedAt` |
| `AI_CONTINUATION` | 継続の判定 | `String(255)` | 前の画像の対象物の続き（継続）として取り込んだときの判定: `自動継続`、`自動継続:〈ルール名〉`、`選択継続`（一覧で選んだ）、`点検で自動継続`（「継続」を押さず、「点検して完了」の一覧でまとめて継続にした。人が 1 件ずつ見た記録ではないので、AI 学習の教師データと精度評価の正解に使わない。フォームで開いて保存すると `自動継続` に替わる）。新しい対象物は空 | `aiContinuation` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 記録の機密区分（`classification` の `levels` の[符号](operations.md#区分の符号と日本語英語の名前)。符号のない区分は名前。[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。保存するときに画像の区分を自動で継ぎ、人は上げるだけ。空ならこの表の区分。無くても動く（表の区分だけになる。2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 記録の情報の種類（`categories` の符号。符号のない種類は名前。`,` 区切り。[レベルと情報の種類](operations.md#レベルと情報の種類)）。画像の種類を自動で継ぎ、人は足すだけ。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_OBSERVATION_AREA`（不可範囲・誤検出）

雲などで見えなかった範囲（不可範囲、`UNSEEN_REASON` に理由）と、観測記録ドックで誤検出にした AI の結果のまわり（`SOURCE` が `AI誤検出`）のポリゴン。`observationStores[].areas.fields`（既定は下の名前）。

- 確認範囲（確認した範囲）は 2026-12-05 に廃止した（担当の完了で、画像全体を見たことにする）。`UNSEEN_REASON` も `SOURCE` の `AI誤検出` もない行（前からある確認範囲）は読まない。消すなら `DELETE FROM TBL_OBSERVATION_AREA WHERE UNSEEN_REASON IS NULL AND SOURCE IS NULL`（サービスを止めてから）。前からある `KIND`・`CLASS_ID` の列は使わない（残っていても動く）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `AREA_ID` | 範囲ID | `String(64)` | 範囲の ID（UUID）。**必須** | `id` |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID | `imageId` |
| `IMAGE_NAME` | 画像名 | `String(255)` | 画像の名前 | `imageName` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 画像の撮像日時 | `imageTime` |
| `NOTE` | 備考 | `String(4000)` | 備考 | `note` |
| `OBSERVER` | 記録者 | `String(255)` | 記録した人 | `recordedBy` |
| `CREATED_AT` | 記録日時 | `Date` | 記録した日時 | `created` |
| `UPDATED_AT` | 修正日時 | `Date` | 直した日時 | `updated` |
| `DELETED_AT` | 削除日時 | `Date` | 削除した日時 | `deleted` |
| `UNSEEN_REASON` | 不可の理由 | `String(40)` | 不可範囲の理由（雲・霞など）。誤検出は空。無ければ不可範囲は使えない（2026-11-19 に追加） | `unseen` |
| `SATELLITE` | 衛星名 | `String(255)` | その画像の衛星名（観測記録と同じ）。以前の範囲は空。無くても動く（2026-11-20 に追加） | `satellite` |
| `SOURCE` | 出どころ | `String(20)` | AI の結果を誤検出にした範囲は `AI誤検出`（AI 学習で必ず背景にする範囲）。不可範囲は空（2026-11-27 に追加。以下の AI の列も同じ） | `aiSource` |
| `AI_LAYER` | AI結果のレイヤー | `String(255)` | 誤検出にした結果のある表・レイヤー（観測記録と同じ） | `aiLayer` |
| `AI_RESULT_ID` | AI結果ID | `String(64)` | その表での結果の ID（観測記録と同じ） | `aiResultId` |
| `AI_SCORE` | AI確信度 | `Double` | その結果の確信度（0〜1） | `aiScore` |
| `AI_MODEL` | AIモデル | `String(255)` | 検出したモデル | `aiModel` |
| `AI_DETECTED_AT` | AI検出日時 | `Date` | 検出した日時 | `aiDetectedAt` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 範囲の機密区分（観測記録と同じ。画像の区分を自動で継ぐ）。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 範囲の情報の種類（観測記録と同じ）。無くても動く（2026-12-24 に追加） | `securityCategory` |

AI の列（`SOURCE` から `AI_DETECTED_AT`、観測記録は `AI_CONTINUATION` まで）がない層には、AI の結果を記録できない・誤検出にできない（理由と足す列の名前を出す［E704］）。人の記録はそのまま保存できる。前からある記録の備考の印 `[AI:…]` は読まない（列へ移すときは [docs/arcgis-setup.md](../arcgis-setup.md#観測記録に-ai-の出どころの列を足す)）。

### `TBL_TAXONOMY`（分類体系）

1 分類 1 行（形状なし）。`PATH` が `#諸元項目` の行は分類ではなく全体（すべての分類・個体）の諸元の項目の定義（`SPECS` に JSON。大分類ごと・分類ごとの項目は各分類の行の `SPEC_FIELDS`）。`observationStores[].taxonomyTable.fields`（既定は下の名前）。

- 保存は、読んだ分類と比べて足す・直す・消す（読んでいない行は消さない）。読めなかったとき（通信の失敗）は前に読んだ分類のまま。一度も読めていないあいだは設定ファイルの分類を出すが、それで表を上書きしないよう分類の保存を断る（「分類を取得できていないので保存しない」。分類体系の編集の「更新」で読めてから。2026-11-29）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `PATH` | 分類 | `String(1000)` | 分類のパス（`船舶 > 貨物船`）。**必須** | `path` |
| `CLASS_ID` | 分類ID | `String(64)` | 分類の ID（UUID）。名前・場所を変えても変わらない。新しい分類は乱数の UUID、この列を足す前からある分類はパスから決まる UUID（v5。だれの PC でもツールでも同じ値）を、次に分類体系を保存したとき・ツールで入れる。観測記録の `CLASS_ID` がこれを指す。無ければ分類 ID は使わない（前と同じ動き。2026-12-01 に追加） | `id` |
| `LEVELS` | 階層名 | `String(1000)` | 階層の名前（`大分類,種別,級`。大分類の行） | `levels` |
| `PARENT_NAME_LEVELS` | 上の分類名も表示する階層 | `String(1000)` | `LEVELS` のうち、分類を上の分類の名前を付けて呼ぶ階層（`派生型`。カンマ区切り。派生型の「改良型」を「〇〇級 改良型」と表示する。[上の分類名も表示](../features/observations.md#上の分類名も表示)）。空なら分類名だけ。なくてもよい（[列を足す](../arcgis-setup.md#上の分類名も表示する階層の列を足す)） | `parentNameLevels` |
| `NAME_LABEL` | 名前の見出し | `String(255)` | 対象物の名前の見出し（船名・機番） | `nameLabel` |
| `MEMBERS` | 個体 | `String(8000)` | その分類の既知の個体の名前（カンマ区切り）。別名・個体の諸元は [`TBL_TAXONOMY_MEMBER`](#tbl_taxonomy_member分類の既知の個体) | `members` |
| `SPECS` | 諸元 | `String(16000)` | 諸元（JSON） | `specs` |
| `LENGTH_M` | 全長（m） | `Double` | 諸元の「全長」の数値（「約 248 m」なら 248）。分類体系を保存すると `SPECS` と一緒に書く。読むときは、`SPECS` の全長と違う数ならこちらを正とする（ArcGIS Pro や SQL で直した値が効き、次の保存で `SPECS` もそろう）。全長のない分類は空。前からある行はツール [`spec_lengths.py`](../arcgis-setup.md#全長の列を足す) で入る。観測記録の「長さからの候補」と、ダッシュボード・SQL での長さの検索・集計に。無くても動く（`SPECS` の中だけ。2026-12-02 に追加） | `length` |
| `PHOTOS` | 参考写真 | `String(8000)` | 参考写真（JSON） | `photos` |
| `ACTIVITIES` | 活動 | `String(2000)` | その大分類の活動（カンマ区切り）。見出しは最初の活動の前に書く（`停止: 停泊,錨泊,移動: 航行`。[書き方](../features/observations.md#活動大分類ごとの切り替え)） | `activities` |
| `PART_PLAN` | 可動部の平面図 | `String(4000)` | その分類の対象物を上から見た平面図と可動部（JSON。`{"outline": [[x, y], …], "parts": [{"id", "name", "shape": "rect"・"circle"・"turn", "at", "states": ["開", "閉"], "colors", "value": {"name": "仰角", "unit": "°"}}]}`）。移動部品は `"shape": "rail"` で、`at` がレールの折れ線（`[x0, y0, x1, y1, …]`、0% の端から）、`body`（部品の大きさ）・`arm`（腕の長さ）・`rest`（腕の向き）・`stand`（描くときの位置 %）・`ends`（端の名前）・`length`（全長 m）・`stops`（定位置 `[["格納位置", 0], …]`）を持つ（2026-12-23）。自分の平面図のない下位の分類にも効く。「分類体系の編集」の「平面図を作る…」で描く。無くても動く（2026-12-01 に追加） | `plan` |
| `SPEC_FIELDS` | 諸元の項目 | `String(4000)` | その分類とその下の分類・個体で使う諸元の項目（JSON。`[{"name": "排水量", "type": "number", "unit": "t"}, {"name": "就役", "off": true}]`。形は全体の項目と同じで `use` も書ける。同じ名前を下の分類で書くとそこから種類・単位を上書き、`"off": true` は上の項目をそこ以下で使わない）。大分類の行に書けば大分類ごとの項目。「分類体系の編集」の分類の「諸元」タブの「項目の追加・整理…」で書く。無くても動く（全体の項目だけ。2026-12-02 に追加） | `fields` |
| `SORT_ORDER` | 並び順 | `Integer` | 並び順 | `order` |

### `TBL_ALERT_RULE`（通報の条件）

1 行 1 条件（形状なし）。`alertReports.rules.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `ALERT_RULE_ID` | 条件ID | `String(64)` | 通報の条件の ID（`ALERT-000001`。[識別符号](#識別符号)） |  |
| `KIND` | 分類 | `String(1000)` | 分類（その分類以下。空欄ですべて。記録の決着していない候補の種別が当たっても合う） | `kind` |
| `ACTIVITIES` | 活動 | `String(2000)` | 活動（カンマ区切り。空欄か `*` ですべて） | `activities` |
| `MIN_CONFIDENCE` | 確度の下限 | `String(64)` | 確度の下限 | `minConfidence` |
| `GEOFENCE_NAME` | ジオフェンス | `String(255)` | ジオフェンスの `NAME`（`*` でどれかの中、空欄で問わない） | `area` |
| `GEOFENCE_ID` | ジオフェンスID | `String(64)` | `GEOFENCE_NAME` のジオフェンスの `GEOFENCE_ID`（[識別符号](#識別符号)）。ジオフェンスの名前を変えても条件が付いてくる。ここに別のジオフェンスの名前・`*`・空欄を入れたときは名前のほうを使うので、直すのは名前だけでよい | `areaId` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 で停止 | `active` |
| `NOTE` | 備考 | `String(1000)` | 条件の説明 | `note` |
| `WEIGHT` | 重み | `Double` | 重要度スコアの条件の重み（0〜1 か 0〜100、空欄は 1） | `weight` |
| `PART_NAME` | 可動部 | `String(100)` | 可動部の名前（ブームなど。空欄でどの可動部でも。下の 3 つがどれも空欄なら可動部を問わない） | `part` |
| `PART_STATES` | 可動部の状態 | `String(1000)` | 可動部の状態（カンマ区切り。空欄で問わない） | `partStates` |
| `PART_CHANGE` | 状態が変わった | `SmallInteger` | 1 でその対象物の前の記録から状態が変わったときだけ（「起立になった」） | `partChange` |
| `PART_TURN_DEG` | 角度の変化（度） | `Double` | この角度以上、その対象物の前の記録から回る部品の角度が変わったときだけ（空欄・0 で問わない） | `partTurn` |

`PART_NAME`〜`PART_TURN_DEG` は 2026-12-01 から。ない表はそのまま読む（可動部の条件なし）。「前の記録」は同じ対象物の、その記録より前でその可動部の状態（角度）を記録した最新の記録。

### `TBL_ALERT_GEOFENCE`（ジオフェンス）

ポリゴン。`alertReports.geofences.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `GEOFENCE_ID` | ジオフェンスID | `String(64)` | ジオフェンスの ID（`GF-000001`。[識別符号](#識別符号)） | `id` |
| `NAME` | 名前 | `String(255)` | ジオフェンスの名前（条件の `GEOFENCE_NAME`） | `name` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 で使わない | `active` |
| `WEIGHT` | 重み | `Double` | 重要度スコアの場所の重み（空欄は 1） | `weight` |
| `NAME_EN` | 英語名 | `String(255)` | 英語の名前（通報の `area.en`。なくてもよい） | `nameEn` |

### `TBL_NAMED_AREA`（地名のポリゴン）

地名・施設名の範囲のポリゴン（記録を含むいちばん小さいものが通報の `place`。通報の項目に `nearKm` を書けば、含むものがないとき近くのものも）。2026-11-24 から**共有の関心地域**も同じ表に置く（[共有の関心地域](../features/images.md#共有の関心地域namedareas)。新しい表は作らず、属性を横に足した）。どの行を何に使うかは `AREA_USE`（用途）で決める: 空・`地名` は今までどおりの地名だけ、`関心地域` は共有の関心地域だけ（新着画像のカード・「関心地域・地点」の「共有」に出て、通報・観測記録の場所の名前には**使わない**）、`両方` はどちらにも。行の追加・変更は「関心地域・地点」の「共有」で全員ができる（ArcGIS Pro で直してもよい。プラグインが書くので作成者・更新者の 4 属性も置き、サービスで編集を許可する: `tools/arcgis/create_tables.py --grant-edit` をもう一度）。設定ファイルは `namedAreas`（なければ `alertReports.namedAreas`）、属性名が違えば `namedAreas.fields`（既定は下の名前）。

`NAMED_AREA_ID`（管理番号）はすべての行に付け、重ならないようにする（依頼・記録との紐付けに使う。`OBJECTID` は地名のデータを入れ直すと変わる）。空の行は保存したときに `NA-000123` の形で付く。付けるのはジオデータベースの属性ルール（Oracle のシーケンス `SEQ_NAMED_AREA_ID`。作り方は [docs/arcgis-setup.md](../arcgis-setup.md#属性ルール地名の管理番号の自動付番)）で、ルールがなければプラグインが「いちばん大きい番号の次」を付け、保存の後にもう一度重なりを確かめる（2 台が同時に付けたら、`OBJECTID` の大きい行が次の番号に）。前からある空の行は `tools/arcgis/named_area_ids.py` か、「共有」の「管理番号のない n 件に付番…」でまとめて付ける。番号を付けると、通報フォーマットの `place.id` に今まで空だった地名の番号も出るようになる。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `NAME` | 地名 | `String(255)` | 地名・施設名・関心地域の名前 | `name` |
| `KIND` | 種類 | `String(64)` | 階層の管理（都道府県・市町村・港・施設など。通報の `placeKinds` にも使う）。プラグインでは設定ファイルの `namedAreas.kinds` から選ぶ | `kind` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 で使わない（地名にも関心地域にも） | `active` |
| `NAME_EN` | 英語名 | `String(255)` | 英語の地名（通報の `place.en`・`places.en`。なくてもよい） | `nameEn` |
| `KIND_EN` | 種類（英語） | `String(64)` | 英語の種類（通報の `placeKind.en`。なくてもよい）。プラグインは保存のとき `namedAreas.kinds` のその種類の `en` を入れる（`en` がなければ空。`kinds` を書かなければ変えない） | `kindEn` |
| `NAMED_AREA_ID` | 管理番号 | `String(255)` | 組織内の管理番号（全体で重ならない。空なら保存時に付番。通報の項目 `place.id`・`places.id`。観測記録の `NAMED_AREA_OBJECTID` はこれではなく `OBJECTID`） | `id` |
| `AREA_USE` | 用途 | `String(16)` | `地名`・`関心地域`・`両方`（空は `地名`）。`関心地域` だけの行は通報・観測記録の場所の名前に使わない | `use` |
| `NAME_KANA` | よみがな | `String(255)` | ひらがなの読み（一覧の並べ替えと検索） | `kana` |
| `NAME_ALIAS` | 別名 | `String(1000)` | 略称・旧名・通称（カンマか読点で区切っていくつでも。検索に使う） | `alias` |
| `COUNTRY_CODE` | 国 | `String(8)` | 国コード（[`TBL_COUNTRY`](#tbl_country国) の `COUNTRY_CODE`。1 地域に 1 つ。「形から」で国のレイヤーから入る） | `country` |
| `CATEGORY_ID` | カテゴリー | `String(64)` | カテゴリーの ID（[`TBL_AREA_CATEGORY`](#tbl_area_category地域のカテゴリー) の `CATEGORY_ID`。名前ではなく ID でつなぐ） | `category` |
| `PARENT_ID` | 上位の管理番号 | `String(255)` | この地域を含む地域の `NAMED_AREA_ID`（「共有」の一覧の「上位の地域別」の木。「カテゴリー別」でも上位の地域の下にぶら下げる） | `parent` |
| `OWNER_GROUP` | 担当チーム | `String(255)` | 受け持つチーム（[`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `GROUP_NAME`） | `ownerGroup` |
| `OWNER_TEAM_ID` | 担当チームID | `String(64)` | 受け持つチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `ownerGroupId` |
| `PRIORITY` | 重要度 | `Integer` | 1（最も高い）〜1000。空は依頼の既定と同じ 500 | `priority` |
| `COLOR` | 色 | `String(32)` | 地図とカードの色（`#rrggbb`）。空はカテゴリーの色 | `color` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_ALERT_LOG`（通報記録）

通報した記録の 1 記録 1 行（形状なし）。建物台帳の建物の状態の変化も 1 変化 1 行。`alertReports.table.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `REPORT_ID` | 通報記録ID | `String(64)` | 通報記録の行の ID（通報 1 回の ID は `BATCH_ID`）（`RPT-000001`。[識別符号](#識別符号)） |  |
| `OBS_ID` | 記録ID | `String(64)` | 観測記録の `OBS_ID`（建物の状態の変化は [`TBL_BUILDING_CHANGE`](#tbl_building_change建物の変更記録) の `CHANGE_ID`）。**必須** | `obsId` |
| `REPORT_NAME` | フォーマット名 | `String(255)` | 使ったフォーマットの名前 | `report` |
| `TEXT` | 通報文 | `String(4000)` | 通報した行 | `text` |
| `REPORTED_AT` | 通報日時 | `Date` | 通報した日時 | `reportedAt` |
| `REPORTED_BY` | 通報者 | `String(255)` | 通報した人 | `reportedBy` |
| `BATCH_ID` | 通報ID | `String(64)` | 1 回の通報の ID | `batch` |
| `MANUAL` | 手動 | `SmallInteger` | 手動で追加した記録は 1 | `manual` |
| `ITEM_TYPE` | 項目の種類 | `String(32)` | 建物台帳の建物の状態の変化は `buildingChange`、観測記録は空（2026-11-30 追加。なくても通報できるが、通知ドック・通報記録から建物を開けない） | `itemType` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 通報した記録の、通報したときの機密区分（[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。MIKAGE が自動で書く。空ならこの表の区分。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 通報した記録の、通報したときの情報の種類。MIKAGE が自動で書く。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_ASSIGNMENT`（分担）

画像ごとの担当（形状なし）。`assignments.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `ASSIGNMENT_ID` | 分担ID | `String(64)` | 分担の ID（`ASSIGN-000001`。[識別符号](#識別符号)） |  |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID。**必須** | `imageId` |
| `IMAGE_NAME` | 画像名 | `String(255)` | 画像の名前 | `imageName` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 画像の撮像日時 | `imageTime` |
| `ASSIGNEE` | 担当者 | `String(255)` | 担当者（`editTracking` と同じユーザー名）。**必須** | `assignee` |
| `STATUS` | 状態 | `String(16)` | `作業中`・`保留`・`完了` | `status` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |
| `TAKEN_AT` | 担当開始 | `Date` | 担当にした日時 | `takenAt` |
| `DONE_AT` | 完了日時 | `Date` | 完了にした日時 | `doneAt` |

### `TBL_HANDOVER_MEMO`（引き継ぎメモ）

1 メモ 1 行（形状なし）。`handover.table.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `MEMO_ID` | メモID | `String(64)` | 引き継ぎメモの ID（`MEMO-000001`。[識別符号](#識別符号)） |  |
| `TEXT` | 本文 | `String(100000)` | メモの全文。**必須** | `text` |
| `MEMO` | 申し送り | `String(4000)` | 手で書いた申し送り | `memo` |
| `PERIOD_START` | 期間開始 | `Date` | メモの期間の始まり | `start` |
| `PERIOD_END` | 期間終了 | `Date` | 期間の終わり（次のメモの始まり） | `end` |
| `WRITTEN_AT` | 作成日時 | `Date` | 書いた日時 | `writtenAt` |
| `WRITTEN_BY` | 作成者名 | `String(255)` | 書いた人 | `writtenBy` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | メモに入った記録・通報・画像の、いちばん高い機密区分（[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。MIKAGE が自動で書く。空ならこの表の区分。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | メモに入った記録・通報・画像の情報の種類を足し合わせたもの。MIKAGE が自動で書く。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_EVENT`（イベント）

イベントの範囲のポリゴン（範囲を持たないなら形状なしのテーブルでもよい）。`events.layer.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `EVENT_ID` | イベントID | `String(64)` | イベントの ID（UUID）。**必須** | `id` |
| `EVENT_NAME` | イベント名 | `String(255)` | 名前。**必須** | `name` |
| `EVENT_KIND` | 種類 | `String(64)` | 地震・津波・事故など | `kind` |
| `STATUS` | 状態 | `String(16)` | `対応中`・`終了` | `status` |
| `START_AT` | 開始 | `Date` | 期間の始まり | `start` |
| `END_AT` | 終了 | `Date` | 期間の終わり | `end` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_EVENT_LINK`（イベントの紐付け）

イベントと項目の 1 組 1 行（形状なし。多対多）。`events.links.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `EVENT_ID` | イベントID | `String(64)` | `TBL_EVENT` の `EVENT_ID`。**必須** | `event` |
| `ITEM_TYPE` | 項目の種類 | `String(16)` | `image`・`observation`・`request`・`building`（建物台帳の建物）。**必須** | `type` |
| `ITEM_ID` | 項目ID | `String(128)` | 画像 ID・記録 ID・依頼 ID・建物 ID。**必須** | `item` |
| `ITEM_LABEL` | 項目名 | `String(1000)` | 一覧に出す名前 | `label` |
| `ITEM_TIME` | 項目の日時 | `Date` | 撮像日時など | `time` |
| `SOURCE` | 出典 | `String(1000)` | カタログ・保存先・台帳（撮像依頼・建物）の URL | `source` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 紐付けた画像・観測記録の、紐付けたときの機密区分（[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。MIKAGE が自動で書く。空ならこの表の区分。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 紐付けた画像・観測記録の、紐付けたときの情報の種類。MIKAGE が自動で書く。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_AI_RESULT`（外部 AI の結果）

外部の AI が書く検出結果（ポリゴンかポイント）。プラグインは読むだけ。`aiResultSources[].fields` で指定（既定なし。`imageId` は必須）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `RESULT_ID` | 結果ID | `String(128)` | 結果の ID | `id` |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像カタログの画像 ID。**必須** | `imageId` |
| `CLASS` | クラス | `String(255)` | AI のクラス（`kinds` で種別に読み替え） | `class` |
| `SCORE` | 確信度 | `Double` | 0〜1 | `score` |
| `MODEL` | モデル | `String(255)` | モデルの名前 | `model` |
| `JOB_ID` | ジョブID | `String(128)` | AI の 1 回の実行の ID。同じ画像・同じモデルの結果は、最新の実行の分だけを出す（[最新の実行だけを出す](../features/ai.md#最新の実行だけを出すfieldsjobid)）。空の結果はすべて出す | `jobId` |
| `DETECTED_AT` | 検出日時 | `Date` | 検出した日時 | `detectedAt` |
| `OBJECT_NAME` | モノの名前 | `String(255)` | 対象物の名前 | `name` |
| `KIND` | 種別 | `String(1000)` | 種別（分類のパス） | `kind` |
| `ACTIVITY` | 活動 | `String(255)` | 活動 | `activity` |
| `LENGTH_M` | 長さ | `Double` | 長さ（m） | `length` |
| `HEADING` | 向き | `Double` | 向き（度） | `heading` |
| `WIDTH_M` | 幅 | `Double` | 幅（m） | `width` |
| `NOTE` | 備考 | `String(4000)` | 備考 | `note` |

### `TBL_DETECTION`（検出結果の転記先）

プラグインの物体検出の結果を転記するレイヤー（ポリゴンか、中心点を書くポイント）。`detectionOutputs[].fields` で指定（既定なし。書いた役割だけ書き込む）。`constants` で決まった値を書く属性（`SOURCE` など）も足せる。観測記録ドックがこのレイヤーも画像 ID で読み、ほかの人の検出を確かめられる（`IMAGE_ID` が要る。読まないなら `"aiResults": false`。[AI 結果](../features/ai.md#ai-結果外部aiプラグイン内の物体検出)）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `DETECTION_ID` | 検出ID | `String(64)` | 検出結果の ID（`DET-000001`。[識別符号](#識別符号)） |  |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID | `imageId` |
| `FILE_NAME` | ファイル名 | `String(255)` | 画像のファイル名 | `fileName` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 撮像日時 | `imageTime` |
| `DETECTED_AT` | 検出日時 | `Date` | 検出した日時 | `detectedAt` |
| `SENT_AT` | 転記日時 | `Date` | 転記した日時 | `sentAt` |
| `CLASS` | クラス | `String(255)` | クラス名 | `class` |
| `CLASS_ID` | クラス番号 | `Integer` | クラスの番号 | `classId` |
| `SCORE` | 確信度 | `Double` | 0〜1 | `score` |
| `MODEL` | モデル | `String(255)` | モデルの名前 | `model` |
| `STATUS` | 状態 | `String(16)` | `AI`・`修正`・`手動`（`statusValues` で変更可） | `status` |
| `LON` | 経度 | `Double` | 中心の経度 | `lon` |
| `LAT` | 緯度 | `Double` | 中心の緯度 | `lat` |
| `AREA_M2` | 面積 | `Double` | 面積（m²） | `area` |
| `LENGTH_M` | 長辺 | `Double` | 長辺（m） | `length` |
| `WIDTH_M` | 短辺 | `Double` | 短辺（m） | `width` |
| `HEADING` | 向き | `Double` | 向き（度） | `angle` |
| `NOTE` | 備考 | `String(4000)` | 備考 | `note` |

### `TBL_PLACE_NAME`（地名検索）

閉域で「座標・地名へ移動」の地名を引くレイヤー（ふつうはポイント）。`geocoders[]` に `{ "type": "features", "url": …, "field": ["PLACE_NAME", "PLACE_NAME_KANA", "PLACE_ALIAS"] }`（地名だけなら `"field": "PLACE_NAME"`）。読み・別名のエイリアスは、読み・別名で見つかったときに候補の横に出る名前になる。

| 属性名 | エイリアス | 型 | 中身 | 設定 |
| --- | --- | --- | --- | --- |
| `PLACE_NAME` | 地名 | `String(255)` | 地名（部分一致で検索。候補に出る名前） | `field`（先頭） |
| `PLACE_NAME_KANA` | 読み | `String(255)` | 読み（ひらがなかカタカナ。なくてもよい） | `field`（2 番目以降） |
| `PLACE_ALIAS` | 別名 | `String(255)` | 別名・略称（複数なら「,」区切りで 1 つの値に。なくてもよい） | `field`（2 番目以降） |

### `TBL_COUNTRY`（国）

国のポリゴン（記録を含むものが通報の `country`・`countryName`。重なるときはいちばん小さいもの）。領海・EEZ を含めた範囲にしておけば海上の記録にも国が付く。陸地だけの範囲でも、通報の項目に `nearKm` を書けば、含む国がないとき近くの国が付く。ほかのシステムの国境レイヤーでもよく、属性名が違えば `alertReports.countries.fields` で合わせる（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `COUNTRY_CODE` | 国コード | `String(8)` | 国コード（ISO 3166 の `JP`・`JPN` など。通報の `country`） | `code` |
| `COUNTRY_NAME` | 国名 | `String(255)` | 国名（通報の `countryName`） | `name` |
| `COUNTRY_NAME_EN` | 国名（英語） | `String(255)` | 英語の国名（通報の `countryName.en`。なくてもよい） | `nameEn` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 で使わない | `active` |

### `TBL_REQUEST_GROUP`（チーム）

撮像依頼などのチーム（だれの依頼か。2026-12-07 までの呼び名は「依頼グループ」）の一覧。1 行 1 チーム。チームは人や業務とともに変わるので、設定ファイルではなくこのテーブルに置く（設定ファイルにはテーブルの URL `requestStores[].groups` だけ。属性名が違えば `requestStores[].groupFields` で合わせる）。行の追加・変更・削除はプラグインの「チーム…」（撮像を依頼する人・撮像計画の担当。2026-11-23 から）で行う。ArcGIS Pro や Portal で直してもよい。プラグインが書くので、作成者・更新者の 4 属性（`CREATED_DATE` ほか。[型と共通の属性](#型と共通の属性)）も置く。2026-11-23 より前に作った環境では `tools/arcgis/create_tables.py --grant-edit` をもう一度実行し、サービスでこのテーブルの編集（追加・更新・削除）を許可する。マップサービス（`…/MapServer/21`）の URL のままなら一覧を見るだけになる。テーブルを読めないときは、依頼に付いているチームで絞り込める（入力は自由入力になる）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `TEAM_ID` | チームID | `String(64)` | チームの ID（`TEAM-000001`。[識別符号](#識別符号)） | `id` |
| `GROUP_NAME` | チーム名 | `String(255)` | チームの名前。台帳・出力履歴の `REQUEST_GROUP` にこの名前が入る（大文字・小文字と前後の空白は区別しない）。**必須** | `name` |
| `MEMBERS` | メンバー | `String(4000)` | メンバーのユーザー名（環境変数 `USERNAME` と同じ。`editTracking.user` を使っていればその名前）。カンマ・読点・空白・改行で区切る。「自分のチーム」の絞り込みと、新しい依頼の最初のチームに使う | `users` |
| `SORT_ORDER` | 表示順 | `Integer` | 一覧に出す順（小さいほど先。空は後ろで名前順） | `order` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 なら新しい依頼には選べない（そのチームの依頼は絞り込みで「（使用停止）」として残る）。空・1 は使う | `active` |
| `NOTE` | メモ | `String(1000)` | チームの説明（絞り込みの吹き出し） | `note` |
| `PARENT_GROUP` | 親チーム | `String(255)` | 上のチームの `GROUP_NAME`（部の下の課など。空はいちばん上。2026-12-05 に追加）。下のチームの人は上のチームの人でもあり（「自分のチーム」・管理番号リストの「チーム」）、上のチームで絞り込むと下のチームの依頼も出る。輪になる親は「チーム…」で保存できない | `parent` |
| `PARENT_TEAM_ID` | 親チームID | `String(64)` | 上のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `parentId` |
| `PORTAL_GROUP` | ポータルのグループ | `String(64)` | メンバーを持つポータル（ArcGIS Enterprise）のグループの ID（2026-12-05 に追加）。入っていれば、そのグループの人がメンバーで `MEMBERS` は使わない（人の出入りはポータルで行う）。プラグインはサインインした人が入っているグループをポータルの `community/self` で知る（`signIn` の `iwa`・`saml` のポータル） | `portalGroup` |
| `COORDINATOR_GROUP` | まとめ役のポータルのグループ | `String(64)` | まとめ役（依頼を承認する人）を持つポータルのグループの ID（2026-12-05 に追加。撮像依頼の承認制）。入っていれば、そのグループの人がまとめ役で `COORDINATORS` は使わない | `coordinatorGroup` |
| `COORDINATORS` | まとめ役 | `String(4000)` | まとめ役のユーザー名（カンマ区切り。`COORDINATOR_GROUP` が空のとき）。まとめ役のいるチームと、その下のチームの依頼は、まとめ役が承認するまで `申請中`（下のチームにまとめ役がいなければ、いちばん近い上のチームのまとめ役が承認する。上のチームのまとめ役は下の依頼も承認できる）。両方空なら承認なし。プラグインでは撮像計画の担当だけが直せる | `coordinators` |
| `DOUBLE_CHECK` | 二重確認 | `SmallInteger` | 1 ならこのチームとその下のチームの人の観測記録を二重確認する（担当の完了で確認待ち。2026-12-07 に追加、tsudo「オプトインで、単位を依頼グループごとに」）。空・0 はしない（記録者のチームと上のチームのどれもしなければ、完了でそのまま確認済み）。この列がない表では、今までどおり全員の記録を確認に回す。プラグインでは撮像計画の担当だけが直せる。[だれの記録を確認に回すか](../features/observations.md#だれの記録を確認に回すかチームの二重確認) | `doubleCheck` |
| `JOIN_RULES` | 結合ルール | `String(1000)` | このチームとその下のチームの人が使う[結合ルール](#tbl_image_join_rule結合ルール)の `RULE_NAME`（カンマ・読点・改行で区切る。2026-12-09 に追加）。開く人の主たるチームとその上のチームのルールを使う（主たるチームを決めていない人は、入っているチームとその上のチームのすべてのルール）。空はルールなし（「結合して開く」で手で作った結合だけ）。この列がない表では結合ルールを使わない。プラグインでは撮像計画の担当だけが直せる | `joinRules` |
| `JOIN_RULE_IDS` | 結合ルールID | `String(1000)` | `JOIN_RULES` のルールの `JOIN_RULE_ID` を同じ順に並べたもの（`JR-000001, JR-000003`。[識別符号](#識別符号)）。名前と数が違うときは名前で判定 | `joinRuleIds` |

「チーム…」でチームの名前を変えると、このチームを指す行の名前もすべて直す: 台帳の `REQUEST_GROUP`・下のチームの `PARENT_GROUP`・上限の配分・共有の関心地域の担当チーム・管理番号リスト・利用者の主たるチーム・ダッシュボードの共有の相手（直せなかった表があれば伝える）。出力履歴・撮像の範囲・承認の記録・配分の記録は、書いたときの名前のまま。ArcGIS Pro などで名前を変えても、[名前の横の ID](#識別符号) が入っていれば紐付けは切れない（入っていない行は旧い名前のチームのまま残るので、`assign_ids.py --old-name チーム 旧い名前=新しい名前` で ID を入れる）。依頼が 1 件でも入っているグループは「チーム…」で削除できない（使わなくなったら `ACTIVE` を 0 にする）。

### `TBL_REQUEST_SHOT`（撮像の範囲）

書き出したシステム向けファイルの 1 行ごとの撮像（2026-11-11 に追加。tsudo「マージした結果、どの範囲になったかも見たい。他方、要求にどう呼応したかも知りたい」）。ポリゴンは撮像するシーンの外形（まとめた行はファイルに書いた四角＝まとめた依頼を囲むパスに平行な四角、1 回の撮像に収まらない大きな範囲は撮像ごとのポリゴン）。依頼ごとの記録は [`TBL_REQUEST_HISTORY`](#tbl_request_history撮像依頼の出力履歴)（依頼の範囲）のまま、その `SHOT_ID` でこの表の行をたどる。軌道を使わずに詰めた行（`orbit: false`・TLE なし）も、依頼の範囲・撮像時刻なしで記録する（2026-11-11 から。1 枚の画像について管理することはこの表に置く: tsudo「個の画像に関して管理する情報はショットのほうがいい」）。`CAPTURED`・`IMAGE_ID` は照合で依頼の行が変わるたびに、その撮像の依頼の行から入れ直す（どれかが撮像済みなら撮像済み、全部が未撮像なら未撮像、ほかは未判定。照合はプラグインの「照合…」と、QGIS なしの定期照合のどちらでも同じ処理）。`UNCOUNTED_SCENES`・`UNCOUNTED_REASON` は「年間撮像上限」の画面で入れる、システムが年間の枚数に数えない分（[`TBL_IMAGING_QUOTA`](#tbl_imaging_quota年間撮像上限)）。`USE_START`・`USE_END`・`PASS_ID` はその撮像で衛星を使う時間とパス（2026-11-14 に追加。軌道の使用時間の上限で、前後の日の撮像と同じパスを数えるのに読む。ない表でも動く）。「置き換えて書き出し」では、その日（システムごとに書き出したときはそのシステム）の前回の行を消してから入れ直す（採否ごと残した出力履歴の行と、照合済みの行の撮像は残す）。テーブルがなくても動く（撮像予定ドックは `MERGED_INTO` でまとめを表示し、範囲は出さない）。`requestStores[].shotFields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SHOT_ID` | 撮像ID | `String(64)` | 撮像の ID（出力 ID と番号）。**必須** | `shotId` |
| `RUN_ID` | 出力ID | `String(64)` | 出力 1 回の ID（出力履歴の `RUN_ID` と同じ） | `runId` |
| `RUN_DATE` | 出力日時 | `Date` | 出力した日時 | `runDate` |
| `TARGET_DAY` | 対象日 | `String(16)` | 対象の日（`2026-11-11`）。**必須** | `day` |
| `TARGET_DATE` | 対象日（日付） | `Date` | 対象の日の日本時間 0 時（ダッシュボードの日付の絞り込み用） | `targetDate` |
| `SYSTEM` | システム | `String(255)` | 書き出した衛星システム | `system` |
| `SATELLITE` | 衛星 | `String(255)` | 撮る衛星 | `satellite` |
| `PASS_TIME` | 撮像時刻 | `Date` | 撮像の真ん中の時刻（軌道から。大きな範囲は最初の撮像） | `passTime` |
| `OFF_NADIR` | オフナディア角 | `Double` | 撮像のオフナディア角（°） | `offNadir` |
| `INCIDENCE` | 入射角 | `Double` | 撮像の入射角（°） | `incidence` |
| `ORBIT_DIR` | 軌道方向 | `String(16)` | `昇交`・`降交` | `orbitDir` |
| `LOOK_SIDE` | 観測方向 | `String(16)` | `右`・`左` | `lookSide` |
| `SCENES` | シーン数 | `Integer` | 連続シーン数（大きな範囲は撮像すべての合計） | `scenes` |
| `SHOT_COUNT` | 撮像回数 | `Integer` | 撮像の回数（1 回に収まらない大きな範囲だけ 2 以上） | `shots` |
| `COVERAGE` | 範囲の割合 | `Double` | 大きな範囲で撮れる割合（%。1 回に収まる行は空。衛星で分担した行はそのショットが撮る分） | `coverage` |
| `REQ_ID` | 依頼ID | `String(64)` | ファイルでその行になった依頼の `REQ_ID` | `requestId` |
| `REQ_IDS` | まとめた依頼ID | `String(4000)` | この撮像で撮る依頼の `REQ_ID`（カンマ区切り、行の依頼が先頭） | `requestIds` |
| `REQ_NAMES` | まとめた依頼の名称 | `String(4000)` | 同じ依頼の名称（読点 `、` 区切り） | `names` |
| `REQ_COUNT` | 依頼件数 | `Integer` | この撮像で撮る依頼の件数（まとめていなければ 1） | `count` |
| `OUTPUT_FILE` | 出力ファイル | `String(1000)` | 書き出したファイル | `file` |
| `SENSOR` | センサー | `String(255)` | 撮るセンサー（センサーモードの `SENSOR`。衛星の「センサー」がなければ空）。年間撮像上限の数え先 | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | 撮るモード（モードのない衛星は空） | `mode` |
| `CAPTURED` | 撮像結果 | `String(16)` | `未判定`・`撮像済み`・`未撮像`（その撮像の依頼の出力履歴の行から。書き出したときは未判定） | `captured` |
| `IMAGE_ID` | 画像ID | `String(255)` | 撮像済みにした画像の ID（ファイルの行になった依頼の行のもの） | `imageId` |
| `UNCOUNTED_SCENES` | 数えない枚数 | `Integer` | システムが年間の枚数に数えない枚数（ノイズ・ジャミングなど。空は全部数える） | `uncounted` |
| `UNCOUNTED_REASON` | 数えない理由 | `String(1000)` | 数えない理由 | `uncountedReason` |
| `USE_START` | 使用開始 | `Date` | 衛星を使い始める時刻（撮像の始まり − システムの準備秒 `useTime.setupSeconds`。軌道を使わずに詰めた行は空）。[軌道の使用時間の上限](../imaging-requests.md) | `useStart` |
| `USE_END` | 使用終了 | `Date` | 衛星を使い終わる時刻（撮像の終わり） | `useEnd` |
| `PASS_ID` | パス番号 | `String(20)` | 撮像のパス（半周）の番号: TLE の周回番号から数えた周回番号と向き（`45123昇`・`45123降`） | `passId` |
| `REQUEST_GROUP` | チーム | `String(255)` | ファイルの行になった依頼のチーム（まとめた撮像は先頭の依頼のチーム）。年間撮像上限の[チームの配分](#tbl_quota_shareチームの配分)の数え先（2026-12-19 に追加。空の前からの撮像は台帳のその依頼のチームで数える。ない表でも動く） | `team` |
| `TEAM_ID` | チームID | `String(64)` | `REQUEST_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `teamId` |

### `TBL_IMAGING_QUOTA`（年間撮像上限）

センサー・モードごとの 1 年の撮像枚数の上限（2026-11-11 に追加。tsudo「センサー、モードごとに、年間撮像枚数の上限があるので、それを管理したい」「年の途中から運用しているので、当初年は現在の消費枚数を設定したい」「9月から1年とかあるので、ウィンドウは変えられるように」）。1 行 1 上限。上限のないセンサー・モードは行を作らない（「全部あるわけではない」）。契約で変わる値なので設定ファイルではなくこのテーブルに置き、[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)（衛星のページの「年間撮像上限」）か ArcGIS Pro・Portal で編集する。プラグインは読むだけ。設定ファイルには `requestStores[].quotas`（属性名が違えば `requestStores[].quotaFields`）。消費は撮像ごとに数えるので、[`TBL_REQUEST_SHOT`](#tbl_request_shot撮像の範囲)（`requestStores[].shots`）も要る。

- **消費** = 当初の消費枚数（`COUNT_FROM` の日が入る年だけ）＋ その年の撮像のうち撮像済みの枚数（`SCENES`）− 数えない枚数（`UNCOUNTED_SCENES`）。`COUNT_FROM` が入る年は、その日より前の撮像は数えない（当初の消費枚数に入っている）
- **見込み** = 出力して結果がまだの撮像の枚数（システムが不採用と答えたもの・未撮像になったものは数えない）。残り = 上限 − 消費 − 見込み
- 撮像がどの上限にかかるかは、撮像の `SENSOR`（なければ衛星名 `SATELLITE`）と `SENSOR_MODE` で決める。`SENSOR_MODE` が空の行は、そのセンサーの全モードの合計にかかる。1 つの撮像が複数の行（モードの行と全モードの行）にかかれば、どれも守る
- 1 年は `YEAR_START_MONTH` の月の 1 日から（日本時間の対象日で区切る）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `QUOTA_ID` | 上限ID | `String(64)` | 上限の ID（`QUOTA-000001`。[識別符号](#識別符号)） | `id` |
| `SENSOR` | センサー | `String(255)` | センサー名（[`TBL_SENSOR_MODE`](#tbl_sensor_modeセンサーモード) の `SENSOR`）か、モードのない衛星なら衛星名。大文字・小文字・記号は区別しない。**必須** | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | モード名（`TBL_SENSOR_MODE` の `SENSOR_MODE`）。空はそのセンサーの全モード | `mode` |
| `ANNUAL_LIMIT` | 年間上限 | `Integer` | 1 年の枚数（シーン数）。空は上限なし（消費だけ数える） | `limit` |
| `YEAR_START_MONTH` | 年の始まりの月 | `SmallInteger` | 1 年が始まる月（1〜12。9 なら 9 月 1 日から翌年 8 月 31 日）。空は 1（1 月から） | `startMonth` |
| `INITIAL_USED` | 当初の消費枚数 | `Integer` | `COUNT_FROM` より前にその年に使った枚数（プラグインで数え始める前の分） | `initialUsed` |
| `COUNT_FROM` | 数え始める日 | `Date` | 撮像の範囲で数え始める日（日本時間）。`INITIAL_USED` を書くときは必須 | `countFrom` |
| `NOTE` | メモ | `String(1000)` | 契約の番号など | `note` |

上限の年をチームに分けるときは [`TBL_QUOTA_SHARE`](#tbl_quota_shareチームの配分)（チームの配分）。

### `TBL_INTEREST_POINT`（関心地点）

一人ひとりが自分で決める関心地点（2026-11-14 に追加。[個人の関心地域・地点](../features/images.md#個人の関心地域地点interests)）。1 行 1 地点。持ち主（`OWNER_USER`）が自分の行だけを読み書きする（大文字・小文字は区別しない）。`interests.points.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `INTEREST_ID` | 関心ID | `String(64)` | ID（UUID）。**必須** | `id` |
| `INTEREST_NAME` | 名前 | `String(255)` | 名前（カードの「写っている地物」に出る）。**必須** | `name` |
| `OWNER_USER` | 持ち主 | `String(255)` | 持ち主のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ。既定は環境変数 `USERNAME`）。**必須** | `owner` |
| `COLOR` | 色 | `String(32)` | 色（`#rrggbb`）。カードの行の背景と地図の色 | `color` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_INTEREST_AREA`（関心地域）

一人ひとりが自分で決める関心地域のポリゴン（2026-11-14 に追加）。属性は [`TBL_INTEREST_POINT`](#tbl_interest_point関心地点) と同じ。`interests.areas.fields`。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `INTEREST_ID` | 関心ID | `String(64)` | ID（UUID）。**必須** | `id` |
| `INTEREST_NAME` | 名前 | `String(255)` | 名前。**必須** | `name` |
| `OWNER_USER` | 持ち主 | `String(255)` | 持ち主のユーザー名。**必須** | `owner` |
| `COLOR` | 色 | `String(32)` | 色（`#rrggbb`） | `color` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_SATELLITE_OUTAGE`（衛星の障害情報）

衛星かシステム（発注先）の障害 1 件で 1 行（2026-11-16 に追加。システムの行は 2026-11-24。[衛星の障害情報](../features/plan.md#衛星の障害情報satelliteoutages)）。プラグインの「衛星・システムの障害情報…」で書く（ArcGIS Pro・Portal で直してもよい）。`SAT_NAME` か `SYSTEM_NAME` のどちらかを入れる（両方あれば衛星の行。`SYSTEM_NAME` の列がない表には衛星の行だけ書ける）。システムの行の影響はそのシステムの衛星すべてにかかり（`STOP_IMAGING` は受付停止）、1 日の件数・枚数の上限はシステムの行だけ。センサー・モードはシステムの行では見ない。復旧しても行は消さない（履歴）。影響のチェックの属性は 1（`はい`・`true` などの文字も可）でその影響あり、空か 0 でなし。上限の属性は空でその影響なし。`satelliteOutages.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `OUTAGE_ID` | 障害ID | `String(64)` | ID（`OUT-20261116-181530-1a2b`）。**必須** | `id` |
| `SAT_NAME` | 衛星名 | `String(255)` | 衛星カタログの名前・ID・別名か、シリーズ名（そのシリーズの全機）。**これか `SYSTEM_NAME` が必須** | `satellite` |
| `SAT_ID` | 衛星ID | `String(64)` | `SAT_NAME` の衛星の `SAT_ID`（[識別符号](#識別符号)。あれば名前より優先）。シリーズ・システムの障害は空 | `satId` |
| `SYSTEM_NAME` | システム名 | `String(255)` | システム（設定ファイルの `requestExports` の `system`）。そのシステムの衛星すべてにかかる。2026-11-24 に追加 | `system` |
| `SENSOR` | センサー | `String(255)` | このセンサーだけ（空は全センサー） | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | このモードだけ（空は全モード） | `mode` |
| `OUTAGE_REASON` | 理由 | `String(1000)` | 障害の理由 | `reason` |
| `START_TIME` | 発生日時 | `Date` | 発生日時（計画停止なら始まる日時）。**必須** | `start` |
| `EXPECTED_END` | 復旧見込み | `Date` | 復旧の見込み。空は未定 | `expected` |
| `RECOVERED_AT` | 復旧日時 | `Date` | 復旧した日時。空はまだ | `recovered` |
| `STOP_IMAGING` | 撮像停止 | `SmallInteger` | 1 で撮像停止（システムの行は受付停止: 期間中の撮像機会をそのシステムに出さない） | `stop` |
| `NO_ASC_RIGHT` | 昇交右不可 | `SmallInteger` | 1 で昇交・右向きを使わない | `noAscRight` |
| `NO_ASC_LEFT` | 昇交左不可 | `SmallInteger` | 1 で昇交・左向きを使わない | `noAscLeft` |
| `NO_DESC_RIGHT` | 降交右不可 | `SmallInteger` | 1 で降交・右向きを使わない | `noDescRight` |
| `NO_DESC_LEFT` | 降交左不可 | `SmallInteger` | 1 で降交・左向きを使わない | `noDescLeft` |
| `LIMIT_OFF_NADIR` | オフナディア角の上限 | `Double` | 障害中のオフナディア角の上限（度） | `maxOffNadir` |
| `LIMIT_PER_DAY` | 1日の撮像回数の上限 | `Integer` | 障害中の 1 日の撮像回数の上限 | `maxPerDay` |
| `LIMIT_SCENES_PER_PASS` | 1パスのシーン数の上限 | `Integer` | 障害中の 1 パスのシーン数の上限 | `scenesPerPass` |
| `LIMIT_INTERVAL_MIN` | 撮像間隔の下限 | `Double` | 障害中の撮像間隔の下限（分） | `minInterval` |
| `NO_NIGHT` | 夜間不可 | `SmallInteger` | 1 で夜間（撮像の場所で太陽が地平線より下）を使わない | `noNight` |
| `LIMIT_ORDERS_PER_DAY` | 1日の件数の上限 | `Integer` | システムの行だけ: 期間にかかる日の、システムへ出す件数の上限（設定ファイルの `limit.count` との小さいほう）。2026-11-24 に追加 | `ordersPerDay` |
| `LIMIT_SCENES_PER_DAY` | 1日の枚数の上限 | `Integer` | システムの行だけ: 期間にかかる日の、システムへ出す枚数の上限（`limit.scenes` との小さいほう）。2026-11-24 に追加 | `scenesPerDay` |
| `OTHER_IMPACT` | その他の影響 | `String(1000)` | 計算に使わない影響（注意として出す） | `other` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_GLOSSARY`（備考の単語集）

備考に使う語 1 つで 1 行（2026-11-17 に追加。[備考の単語集](../features/observations.md#備考の単語集glossary)）。プラグインは読むだけで、ArcGIS Pro・Portal で直す。同じ語が 2 行にあれば 1 語にまとめる（表記ゆれ・よみ・大分類は両方のもの）。`glossary.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `TERM_ID` | 語ID | `String(64)` | 語の ID（`TERM-000001`。[識別符号](#識別符号)） |  |
| `TERM` | 語 | `String(255)` | 備考に使う語（`入港`・`停泊中`）。**必須** | `term` |
| `VARIANTS` | 表記ゆれ | `String(1000)` | この語に直す別の書き方（`入航,入湊`。カンマ・読点区切り） | `variants` |
| `READING` | よみ | `String(255)` | よみ（ひらがな、カンマ区切りで複数）。よみを打っても候補に出す | `reading` |
| `ROOT_KIND` | 大分類 | `String(1000)` | この語を出す大分類（`船舶`、カンマ区切りで複数）。空はすべて | `kinds` |
| `DESCRIPTION` | 説明 | `String(1000)` | 候補の横に出す説明 | `description` |
| `SORT_ORDER` | 並び順 | `Integer` | 候補の並び順（小さい順。空は後ろ） | `order` |

### `TBL_TRAINING_EXERCISE`（判読の練習の問題）

[判読の練習](../features/screen.md#練習モードtraining)の組織の問題 1 つで 1 行（2026-11-22 に追加）。形状は問題の範囲（解く人の地図に橙の点線で出し、地図をそこへ動かす。空は画像の全体）。判読の練習の指導者が本番の MIKAGE の「判読の練習の問題を作る…」で書き（ArcGIS Pro・Portal で入れてもよい）、練習モードでは「判読の練習…」を開くたびに読む（読むだけ）。この表と `TBL_TRAINING_ANSWER` の書き込みの権限は指導者だけに、ほかの人は読むだけにするとよい。正解は `TBL_TRAINING_ANSWER` に `EXERCISE_ID` で結ぶ。正解のない問題・使えない行は出さず、練習モードの間に理由を出す。属性名は下の名前で決まり（大文字・小文字は問わない。`fields` はない）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `EXERCISE_ID` | 問題ID | `String(64)` | 問題の ID（`HARBOR-01`）。正解・結果がこれで結ぶ。**必須** |  |
| `TITLE` | 題名 | `String(255)` | 一覧に出す題名（空は ID） |  |
| `INSTRUCTION` | 指示文 | `String(4000)` | 解く人への指示（何を・どこまで記録するか） |  |
| `EXERCISE_TYPE` | 種類 | `String(32)` | `見つける`・`見分ける`・`測る`・`変化を見つける`（`find`・`identify`・`measure`・`change` も可）。**必須** |  |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像カタログの画像 ID。練習用のカタログになければ本番の画像カタログ（`imageCatalogs`、`fields.id` のあるもの）で引いて開く（読むだけ） |  |
| `IMAGE_SOURCE` | 画像のファイル | `String(1000)` | 画像 ID がないときの画像のファイルか URL（その PC から開けるもの）。`IMAGE_ID` かこれが**必須** |  |
| `BEFORE_IMAGE_ID` | 前の画像ID | `String(255)` | 変化を見つける問題の前の画像の ID |  |
| `BEFORE_IMAGE_SOURCE` | 前の画像のファイル | `String(1000)` | 前の画像のファイルか URL。変化を見つける問題は前の画像が**必須** |  |
| `TARGET_KINDS` | 対象の種別 | `String(1000)` | 記録する種別（`船舶`。`;` 区切りで複数。その下の種別も含む）。空はすべて |  |
| `DIFFICULTY` | 難しさ | `String(32)` | 一覧に出す難しさ（`易`・`中`・`難` など） |  |
| `TIME_LIMIT_MIN` | 制限時間 | `Double` | 制限時間（分）。空は制限なし。試験は時間が来たら自動で提出 |  |
| `EXERCISE_MODE` | 形式 | `String(16)` | `練習` か `試験`（空は練習）。試験は 1 回だけ（この表の結果とこの PC の結果で数える）・ヒントなし |  |
| `SHOW_ANSWERS` | 答えを見せる | `SmallInteger` | 0 で答え合わせに正解の場所と解説を出さない（点と合否だけ）。空は出す |  |
| `PASS_SCORE` | 合格点 | `Double` | 合格点（0〜100）。空は採点の決まりの合格点 |  |
| `SCORING` | 採点の決まり | `String(4000)` | この問題だけの採点の決まり（JSON。設定ファイルの `training.scoring` と同じ書き方で、変える所だけ） |  |
| `COURSE_NAME` | コース | `String(255)` | コース（一覧はコースごと） |  |
| `COURSE_ORDER` | コースの中の順番 | `Integer` | コースの中の順番（「次の問題へ」の順） |  |
| `ROLES` | 対象の担当 | `String(1000)` | この問題を出す担当の符号（`OBSERVER,ANALYST`）。空はだれにでも |  |
| `ACTIVE` | 出す | `SmallInteger` | 0 で出さない（作りかけ）。空は出す |  |

### `TBL_TRAINING_ANSWER`（判読の練習の正解）

判読の練習の正解の対象物 1 つで 1 点（2026-11-22 に追加）。経験者が確かめた答えを入れる。形状は対象物の場所（中心）。変化を見つける問題で消えた対象物（`消失`）は前の画像での場所。属性名は下の名前で決まり。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `ANSWER_ID` | 正解ID | `String(64)` | 正解の ID（`ANS-000001`。[識別符号](#識別符号)） |  |
| `EXERCISE_ID` | 問題ID | `String(64)` | 問題の ID（`TBL_TRAINING_EXERCISE`）。**必須** |  |
| `ANSWER_NO` | 番号 | `Integer` | 地図と答え合わせの番号（空は表の順に空いている番号） |  |
| `KIND` | 種別 | `String(1000)` | 分類体系の種別（`船舶 > 貨物船 > コンテナ船`）。近い種別には部分点 |  |
| `ACTIVITY` | 活動 | `String(255)` | 活動（`停泊`・`航行` など。空は採点しない） |  |
| `LENGTH_M` | 長さ | `Double` | 長さ（m）。測る問題で採点する |  |
| `WIDTH_M` | 幅 | `Double` | 幅（m） |  |
| `HEADING` | 向き | `Double` | 向き（度。北から時計回り、後ろから前） |  |
| `CHANGE_KIND` | 変化 | `String(16)` | 変化を見つける問題の `来た`・`継続`・`消失` |  |
| `ANSWER_POINTS` | 配点 | `Double` | この答えの配点（空は 10） |  |
| `TOLERANCE_M` | 位置の許容 | `Double` | この答えの位置の許容（m。空は採点の決まり） |  |
| `REQUIRED` | 必ず見つける | `SmallInteger` | 0 で加点の答え（見つければ加点、見落としても減らない）。空は 1 |  |
| `EXPLANATION` | 解説 | `String(4000)` | 答え合わせに出す解説（見分け方の手がかり） |  |
| `REFERENCE_IMAGE` | 参考写真 | `String(1000)` | 参考写真のファイルか URL |  |

### `TBL_TRAINING_RESULT`（判読の練習の結果）

判読の練習の提出 1 回で 1 行（2026-11-22 に追加）。練習モードの中で本番に書き込むのはこの表だけ。表がなければ（`training.exercises.results` を書かなければ）結果はその PC だけに残す。送れなかった結果は、次に「判読の練習…」を開くときに送り直す。ない属性は書かない。判読練習の指導者の「判読の練習の成績…」は、この表のすべての行（`DETAIL` も）を読む。判読する人には書き込み（足すだけ）、指導者には読む権限を与える。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `TRAINING_RESULT_ID` | 結果ID | `String(64)` | 練習の結果の ID（`TRES-000001`。[識別符号](#識別符号)） |  |
| `EXERCISE_ID` | 問題ID | `String(64)` | 問題の ID（組織の問題。見本の問題は `見本:sample-find` のように頭に `見本:`） |  |
| `TITLE` | 題名 | `String(255)` | 問題の題名（そのときの） |  |
| `COURSE_NAME` | コース | `String(255)` | コース |  |
| `USER_NAME` | 解いた人 | `String(255)` | 解いた人（作成者の 4 属性と同じ利用者名。`editTracking`） |  |
| `EXERCISE_MODE` | 形式 | `String(16)` | `練習` か `試験` |  |
| `ATTEMPT` | 何回目 | `Integer` | その問題の何回目か |  |
| `STARTED` | 始めた日時 | `Date` | 始めた日時 |  |
| `FINISHED` | 提出した日時 | `Date` | 提出した日時 |  |
| `SECONDS` | かかった秒数 | `Integer` | かかった秒数 |  |
| `SCORE` | 点 | `Double` | 点（0〜100） |  |
| `PASSED` | 合格 | `SmallInteger` | 1 で合格 |  |
| `FOUND` | 見つけた数 | `Integer` | 見つけた答えの数 |  |
| `MISSED` | 見落とした数 | `Integer` | 見落とした答えの数 |  |
| `EXTRA` | 誤りの数 | `Integer` | 答えにない記録の数 |  |
| `KIND_SCORE` | 種別の正しさ | `Double` | 見つけた答えの種別の正しさ（%） |  |
| `HINTS` | ヒントを見た回数 | `Integer` | ヒントを見た回数 |  |
| `DETAIL` | 答えごとの結果 | `String(30000)` | 答えごとの結果と項目ごとの点（JSON。取り違えた種別の集計に使う） |  |

### `TBL_IMAGE_CORRECTION`（画像の幾何補正）

[クイック幾何補正](../features/enhance.md#クイック幾何補正)で直した画像のファイル 1 つで 1 行（2026-11-23 に追加）。プラグインの「クイック幾何補正」の「保存」で書き（同じ画像のファイルの行があれば上書き）、画像を開くたびに画像 ID で読んで、だれが開いても補正した位置で表示する。「保存した補正を削除」で行を消すと、補正なしに戻る。補正した画像はファイルを変えない（この表の値から、開いた PC で作り直す）。`imageCorrections.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CORRECTION_ID` | 補正ID | `String(64)` | 幾何補正の ID（`CORR-000001`。[識別符号](#識別符号)） |  |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像カタログの画像 ID（カタログ外の画像はファイル名。観測記録の `IMAGE_ID` と同じ）。**必須** | `imageId` |
| `IMAGE_FILE` | 画像のファイル | `String(1000)` | 画像のファイル（フォルダのレコードはフォルダからのパス、ほかはファイル名。観測記録の `IMAGE_FILE` と同じ）。空はその画像のどのファイルにも | `imageFile` |
| `TIE_POINTS` | 目印の点 | `String(4000)` | 目印の点（JSON: `[[画素X, 画素Y, 経度, 緯度], …]`。画素は元のファイルの左上から右・下、経緯度は本当の位置（WGS 84）。40 点まで）。**必須**（目印なしは `[]`） | `points` |
| `USE_DEM` | 地形の補正 | `SmallInteger` | 1 で地形（DEM）でも補正する | `terrain` |
| `LOOK_AZIMUTH` | 衛星の方角 | `Double` | 入力した衛星の方角（度。画像の場所から見た衛星の方位、北から時計回り）。空はファイルから読む | `toward` |
| `INCIDENCE_ANGLE` | 入射角 | `Double` | 入力した入射角（度）。空はファイルから読む | `incidence` |
| `RESIDUAL_M` | 残差 | `Double` | 保存したときの目印の点の残差（m、二乗平均。3 点以上のとき） | `residual` |
| `CORRECTED_BY` | 補正した人 | `String(255)` | 保存した人（作成者の 4 属性と同じ利用者名） | `by` |
| `CORRECTED_AT` | 補正した日時 | `Date` | 保存した日時 | `at` |

### `TBL_AREA_CATEGORY`（地域のカテゴリー）

共有の関心地域のカテゴリー（2026-11-24 に追加。tsudo「新しいテーブルとして、カテゴリーを整理しよう」）。1 行 1 カテゴリー、`PARENT_ID` で木にする（港湾 ▸ 軍港 など）。地域（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）の `CATEGORY_ID` がこの表の `CATEGORY_ID` を持つ（名前を変えても地域とのつながりは変わらない）。追加・変更・並べ替え・削除は「関心地域・地点」の「共有」の「カテゴリー…」（メニュー「基礎情報 ▸ 地域・建物のカテゴリー…」でも）で全員ができる。ID を変えると、そのカテゴリーの地域と建物（[`TBL_BUILDING`](#tbl_building建物台帳)）の `CATEGORY_ID`、下のカテゴリーの `PARENT_ID` も直す。地域・建物・下のカテゴリーが 1 件でもあるカテゴリーは削除できない（使わなくなったら `ACTIVE` を 0 に）。`namedAreas.categories`（URL か `{ "url", "fields" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CATEGORY_ID` | カテゴリーID | `String(64)` | ID（英数字と `-` `_`。`PORT-NAVAL` など）。**必須** | `id` |
| `CATEGORY_NAME` | カテゴリー名 | `String(255)` | 名前（一覧・カードに出る） | `name` |
| `CATEGORY_NAME_EN` | カテゴリー名（英語） | `String(255)` | 英語の名前 | `nameEn` |
| `PARENT_ID` | 上位のカテゴリー | `String(64)` | 上位のカテゴリーの `CATEGORY_ID`（空はいちばん上） | `parent` |
| `SORT_ORDER` | 表示順 | `Integer` | 同じ上位の中での順（小さいほど先） | `order` |
| `COLOR` | 色 | `String(32)` | 色（`#rrggbb`）。色のない地域はこの色（空なら上位のカテゴリーの色） | `color` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 なら地域の入力で選べない（そのカテゴリーの地域はそのまま） | `active` |
| `NOTE` | メモ | `String(1000)` | 説明 | `note` |

### `TBL_REQUEST_AREA_CHANGE`（依頼の範囲の変更記録）

地域（共有の関心地域、[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）の形が変わって、MIKAGE がその地域から作った依頼（[`TBL_IMAGING_REQUEST`](#tbl_imaging_request撮像依頼台帳) の `NAMED_AREA_ID`・`AREA_FOLLOW`）の範囲を合わせた記録（2026-11-24 に追加。tsudo「ネームドエリアの形状が更新されたら、撮像依頼も連動して更新されるようなパイプラインが欲しい」）。1 行 1 依頼 1 回。ポリゴンは**合わせる前の依頼の範囲**（「元に戻す」の行は、元に戻す前の範囲）。プラグインは行を足すだけで、変えも消しもしない。撮像依頼ドックの「範囲の変更記録…」で新しい順に見て、「更新」の行（その依頼の最後の変更）を元に戻せる（範囲を合わせる前に戻し、その依頼は地域の形に合わせるをオフ）。テーブルがなくても範囲は合わせる（記録が残らず、あとで元に戻せない）。`requestStores[].areaChanges`（属性名が違えば `requestStores[].areaChangeFields`、既定は下の名前）。

- **いつ合わせるか**: 「関心地域・地点」の「共有」で地域の形を直して保存したとき（すぐ。結果を画面で出す）と、撮像計画ファイル出力の「計算」の前（ArcGIS Pro などほかで直した分。地名のレイヤーの最終編集日時が前回から動いたときだけ見る）
- **合わせる依頼**: 状態が有効・停止で、地域の形に合わせる（`AREA_FOLLOW` = 1）の依頼。完了の依頼と、地域の形に合わせるがオフの依頼は変えない（オフの依頼は撮像依頼ドックの「地域」の列に ⚠ が付く）
- **合わせない地域**: 使用停止・地名の表にない（削除か管理番号の変更）・同じ管理番号が 2 行以上 の地域は合わせず、理由を残す（「対象外」）
- **保留**: ほかの人が先に依頼を変えていたときは保存せず「保留」と残し、次の「計算」でまた試す
- 出力履歴（[`TBL_REQUEST_HISTORY`](#tbl_request_history撮像依頼の出力履歴)）の行は書き換えない。今日以降の行でシステムの採否が不明のものは撮像予定ドックの「理由」に「出し直し候補」（その日を書き出し直すと新しい範囲で出る）、採用済みのものは「システムには前の形で採用済み」（書き出し直しても採否は新しい範囲の行に引き継がない）と出る

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CHANGE_ID` | 変更ID | `String(64)` | ID（UUID） | `id` |
| `NAMED_AREA_ID` | 地域の管理番号 | `String(255)` | 依頼の地域の管理番号（`TBL_NAMED_AREA` の `NAMED_AREA_ID`） | `areaId` |
| `REQ_ID` | 依頼ID | `String(64)` | 依頼の ID（`TBL_IMAGING_REQUEST` の `REQ_ID`）。**必須** | `requestId` |
| `REQ_NAME` | 依頼の名称 | `String(255)` | そのときの依頼の名称 | `name` |
| `CHANGE_ACTION` | 結果 | `String(16)` | 更新（範囲を地域の形にした）・保留（保存できず、次の計算でまた試す）・対象外（地域が使用停止など）・元に戻す | `action` |
| `REASON` | 理由 | `String(1000)` | 理由（「地域「横須賀港」の形に合わせた」「ほかの人が先に依頼を変更」など） | `reason` |

いつ・誰がは作成者の 4 属性（[`editTracking`](operations.md#作成者更新者の記録edittracking)）で残る。

### `TBL_IMAGE_REVIEW`（画像の評価）

画像が判読に使用できるかを、地名ごとに評価する表（2026-11-24 に追加。tsudo「4は、形状ありで、ネームドエリアごと1行にしようか」）。1 行が画像 1 枚 × 地名 1 つ。形状は地名のポリゴンのうち画像に写っている部分（地名のポリゴンを画像の範囲で切ったもの）で、地図やダッシュボードでそのまま色分けできる。`NAMED_AREA_ID` と `NAMED_AREA_NAME` が空の行は画像全体（地名から離れた海など）。同じ画像と地名をもう一度評価すると（だれが評価しても）同じ行を書き直し、評価者は最後に評価した人になる。未選択に戻すとその行を消す。地名に管理番号がなければ地名で見分ける。

「観測記録」の分担の行の下の「評価…」で付ける（分担の「完了」で、まだ評価のない画像なら窓が開く）。画像カタログの一覧の「評価」の列に出る。撮像依頼の照合では、依頼の範囲にかかる地名の評価がすべて「不可」の画像（かかる地名がなければ画像全体が「不可」の画像）を撮像済みに数えない。もう撮像済みの行は「撮像予定」と「計画と実績の照合」で印を付けるだけで、変えない。`imageReviews`（URL か `{ "url", "fields", "where", "areas" }`。`areas` は評価に出す地域の基準、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `REVIEW_ID` | 評価ID | `String(64)` | ID（`REV-20261124-101500-a1b2`。書き直しても変えない）。**必須** | `id` |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID（観測記録・分担と同じ）。**必須** | `imageId` |
| `IMAGE_NAME` | 画像名 | `String(255)` | 画像の名前 | `imageName` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 画像の撮像日時 | `imageTime` |
| `SATELLITE` | 衛星 | `String(255)` | 画像の衛星 | `satellite` |
| `NAMED_AREA_ID` | 地名の管理番号 | `String(255)` | 地名の管理番号（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン) の `NAMED_AREA_ID`。空は画像全体） | `areaId` |
| `NAMED_AREA_NAME` | 地名 | `String(255)` | 地名（付けたときの名前） | `areaName` |
| `RATING` | 評価 | `String(16)` | `可`・`一部`・`不可`。**必須** | `rating` |
| `VISIBLE_PCT` | 可視率（%） | `Double` | その地名が雲・霞・影などに隠れず見えている割合（0〜100 の 10 刻み。分からなければ空） | `visible` |
| `REASONS` | 理由 | `String(1000)` | 理由（不可の理由の言葉を `,` 区切り。`雲,霞`） | `reasons` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |
| `REVIEWED_BY` | 評価者 | `String(255)` | 最後に付けた人（作成者の 4 属性と同じ利用者名） | `reviewedBy` |
| `REVIEWED_AT` | 評価日時 | `Date` | 最後に付けた日時 | `reviewedAt` |

### `TBL_REFERENCE_INFO`（参考情報）

画像の外から知った情報（発表・航行警報・報道・ほかの部署からの通報など）を、出典と確度をつけて場所と日時で残すレイヤー（2026-11-24 に追加。設計方針案「画像の評価・システムの障害・参考情報」の 7）。1 行が情報 1 件、形状はその場所の点（分からなければ空）。ドック「参考情報」で登録・編集し、地図に点で出る。「観測記録」で画像を選ぶと、その撮像日時の前後 `days` 日（既定 7 日）のうち、画像の範囲にある情報と、画像に写る地名（`NAMED_AREA_ID`）の情報の件数が「参考情報 n 件」に出る。だれでも見て登録・編集でき、削除は作成者（作成者の 4 属性の `CREATED_USER`）か管理者だけ（作成者の分からない行はだれでも）。`referenceInfo.layer`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `INFO_ID` | 情報ID | `String(64)` | ID（`REF-20261124-103000-1a2b`。編集しても変えない）。**必須** | `id` |
| `TITLE` | 題名 | `String(255)` | 題名。**必須** | `title` |
| `INFO_TIME` | 出来事の日時 | `Date` | 出来事の日時（発表の日時ではなく、起きた・見られた日時）。**必須** | `time` |
| `PUBLISHED_AT` | 発表日時 | `Date` | 発表・入手の日時 | `published` |
| `SOURCE` | 出典 | `String(255)` | 出典（発表した組織・媒体。入力欄は過去の出典を候補に出す） | `source` |
| `SOURCE_REF` | 文書番号・URL | `String(1000)` | 文書番号か URL（URL ならドックから開ける） | `sourceRef` |
| `RELIABILITY` | 確からしさ | `String(64)` | 確度（観測記録の確度と同じ言葉。既定は `確定`・`推定`・`不明`） | `reliability` |
| `SUMMARY` | 要旨 | `String(4000)` | 要旨 | `summary` |
| `KIND` | 分類 | `String(1000)` | 分類体系の種別（`船舶 > 支援船`） | `kind` |
| `NAMED_AREA_ID` | 地名の管理番号 | `String(255)` | 何についての情報か（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン) の `NAMED_AREA_ID`） | `areaId` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 参考情報の機密区分（`classification` の `levels` の[符号](operations.md#区分の符号と日本語英語の名前)。符号のない区分は名前。[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。入力欄で選ぶ。空ならこの表の区分。無くても動く（2026-12-23 に追加） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 参考情報の情報の種類（`categories` の符号。符号のない種類は名前。`,` 区切り）。登録する人が選ぶ。無くても動く（2026-12-24 に追加） | `securityCategory` |

### `TBL_REFERENCE_LINK`（参考情報の紐付け）

参考情報とイベント・対象物・観測記録・建物の紐付け（1 行が 1 組。同じ参考情報と項目をもう一度紐付けても 1 行のまま）。「観測記録」の記録の「参考情報 ▾」と、「イベント」の「参考情報」の欄と、「建物」の「参考情報に紐付け…」で紐付ける。紐付けを外しても参考情報と項目はそのまま。`referenceInfo.links`（URL か `{ "url", "fields", "where" }`、既定は下の名前。なければ紐付けは使わない）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `INFO_ID` | 情報ID | `String(64)` | 参考情報の ID（`TBL_REFERENCE_INFO` の `INFO_ID`）。**必須** | `info` |
| `ITEM_TYPE` | 項目の種類 | `String(16)` | `event`（イベント）・`thing`（対象物）・`observation`（観測記録）・`building`（建物台帳の建物）。**必須** | `type` |
| `ITEM_ID` | 項目ID | `String(255)` | イベント ID・対象物 ID（観測記録の `OBJECT_ID`）・記録 ID・建物 ID。**必須** | `item` |
| `LABEL` | 項目名 | `String(255)` | 一覧に出す名前（紐付けたときの名前） | `label` |

### `TBL_TAXONOMY_MEMBER`（分類の既知の個体）

分類体系の既知の個体（艦名・機番など）が自分で持つもの: 別名・個体の諸元・参考写真・備考・可動部の平面図（1 個体 1 行、形状なし。2026-11-27 に追加）。「分類体系の編集」でツリーの個体（◆）を選んで編集する。`observationStores[].taxonomyTable.members`（URL か `{ "url", "fields" }`、既定は下の名前。`taxonomyTable` は `{ "url": …, "members": … }` の形で書く）。なければ個体は名前だけ（`TBL_TAXONOMY` の `MEMBERS`）で、個体の画面の別名・諸元は編集できない。

- `MEMBER_ID` は名前を変えても、別の分類へ移しても変わらない。行はプラグインが足す・直す・消す（分類の保存と一緒に、変えた行だけ）
- `TBL_TAXONOMY` の `MEMBERS` にも名前を書き続ける（前の版のプラグインやダッシュボードはそちらを読む）。この表にだけある行は、その分類の個体の最後に並ぶ。`MEMBERS` にだけある名前は、別名・諸元のない個体
- 別名は `ALIASES` にカンマ区切りで（SQL やダッシュボードで引けるよう、ほかの諸元と分けて持つ）。分類がなくなった行は読まない（次に保存したときに消す）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `MEMBER_ID` | 個体ID | `String(64)` | 個体の ID（UUID）。**必須** | `id` |
| `CLASS_PATH` | 分類 | `String(1000)` | 個体の分類のパス（`TBL_TAXONOMY` の `PATH`）。**必須** | `path` |
| `MEMBER_NAME` | 個体名 | `String(255)` | 個体の名前（`MEMBERS` の名前と同じ）。**必須** | `name` |
| `ALIASES` | 別名 | `String(1000)` | 別名（カンマ区切り。`DDH-184,Kaga`） | `aliases` |
| `SPECS` | 諸元 | `String(16000)` | 個体の諸元（JSON。別名のほか。書いていない項目は分類の値） | `specs` |
| `LENGTH_M` | 全長（m） | `Double` | 個体が自分で持つ諸元の「全長」の数値（`TBL_TAXONOMY` の `LENGTH_M` と同じ扱い。自分の全長がなければ空で、分類の全長を使う）。無くても動く（2026-12-02 に追加） | `length` |
| `PHOTOS` | 参考写真 | `String(8000)` | 個体の参考写真（URL を改行区切り） | `photos` |
| `NOTE` | 備考 | `String(4000)` | 備考 | `note` |
| `SPEC_FIELDS` | 諸元の項目 | `String(4000)` | この個体だけの諸元の項目と、分類から来る項目のうちこの個体で使わないもの（JSON。`TBL_TAXONOMY` の `SPEC_FIELDS` と同じ形）。個体の「諸元」タブの「この個体の項目…」で書く。無くても動く（2026-12-02 に追加） | `fields` |
| `PART_PLAN` | 可動部の平面図 | `String(4000)` | この個体だけの平面図と可動部（JSON。`TBL_TAXONOMY` の `PART_PLAN` と同じ形で、分類の平面図の写しを丸ごと持つ。部品の `id` は分類のものを引き継ぐ）。空なら分類の平面図を使う。個体の「可動部」タブで描く。無くても動く（2026-12-23 に追加。[足し方](../arcgis-setup.md#個体の平面図の列を足す)） | `plan` |
| `SORT_ORDER` | 並び順 | `Integer` | 分類の中での並び順 | `order` |

### `TBL_FEATURE_USE`（機能の使われ方）

どのメニュー・ボタン・ドックがどれだけ使われているかの記録（2026-11-28 に追加。tsudo「どう使われているか収集してみる？」。[機能の使われ方](operations.md#機能の使われ方featureuse)）。使われない機能を奥にしまうなど、画面を絞る判断に使う。プラグインが日・担当・機能・どこから（メニュー・ツールバー・キー・ドックの中…）ごとの回数を PC の中で数え、1 時間ごとに増えた分を行として足す（変えも消しもしない）。同じ日・機能の行が何行もあるので、**回数は `USE_COUNT` の合計**で見る（「機能の使われ方…」とダッシュボードの集計はどちらも合計）。迷い・ヘルプ・エラーの行（`PLACE_KIND` に `:` があるもの、`HELP_FROM`・`HELP_PAGE`・`HELP_FIND`・`HELP_MISS`・`ERROR`）は使った回数ではないので、使った回数を合計するときは除く。`featureUse`（URL か `{ "url", "fields", "sendMinutes" }`、既定は下の名前）。

- **利用者名は入れない**: `USER_KEY` は QGIS のプロファイルごとにくじで作った番号で、名前やコンピューター名から作っていない（人数を数えるためだけ）。同じ人が 2 台の PC で使うと 2 人に数える。**作成者・更新者の 4 属性（[`editTracking`](operations.md#作成者更新者の記録edittracking)）は付けない**（付けると利用者名が入る）。`tools/arcgis/create_tables.py` もこの表には付けない。ArcGIS の編集者トラッキングもこの表では有効にしない
- 入力した文字（ヘルプで見つからなかった検索語のほか）・選んだ値・画像や記録の中身・ファイル名・座標は入れない。ボタンの名前の数字は `#` に置き換える（「通知（3）」は「通知」）
- 送れない間は PC に残し、次に送る。答えが届かなかった送信は `SEND_ID` で届いた行の数を確かめ、届いていない行だけを送り直す（二重に数えず、途中まで届いた残りも落とさない）。サーバーが一部の行だけ断ったときは、断った行だけを PC に残す
- 1 回に送るのは 200 行まで（ArcGIS の `applyEdits` 1 回分。2026-11-29 までの版は 500 行を 3 回に分けて送っていた）
- 集計はサーバーの統計（`outStatistics`・`groupByFieldsForStatistics`）で行う。行が多いので、サービスは集計のページング（ArcGIS Enterprise 10.7 以降）に対応しているとよい

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `USE_DATE` | 日 | `Date` | 使った日（その PC の日の 0 時）。**必須** | `date` |
| `USER_KEY` | 利用者の符号 | `String(32)` | QGIS のプロファイルごとの番号（16 桁の英数字。名前ではない）。**必須** | `user` |
| `ROLE_NAMES` | 担当 | `String(255)` | そのときの担当のコード（`OBSERVER,INTERPRETER` のようにカンマ区切り。空は担当を選んでいない人） | `roles` |
| `DOCK_NAME` | ドック | `String(255)` | ドックの中のボタンなら、そのドックの名前（メニューの項目は空）。`ERROR` はエラーが出た画面（「メッセージバー」も） | `dock` |
| `FEATURE_NAME` | 機能 | `String(255)` | メニューの項目の名前（「撮像依頼」「監査ログ…」）か、ドックの中のボタン・タブ・リストの名前（「記録」「タブ: 分類」「選択: 種別」）。`MIKAGE` は起動。迷いの行は「メニュー: 撮像依頼」（何も選ばずに閉じたメニュー）・ダイアログの名前、`HELP_FROM` は画面、`HELP_PAGE` はヘルプの節の見出し、`HELP_MISS` は見つからなかった検索語、`ERROR` はエラーコード（`E104`）。**必須** | `feature` |
| `PLACE_KIND` | どこから | `String(16)` | `MENU`（メニュー）・`TOOLBAR`（ツールバー）・`KEY`（キー）・`MAP_MENU`（地図の右クリック）・`HELP`（ヘルプのリンク）・`COMMAND`（ミカゲと話す。2026-11-28 までは文で操作）・`OTHER`（そのほか）・`DOCK`（ドックの中）・`SHOWN`（ドックを表示した）・`START`（起動）。迷い（2026-11-28）は「種類:幅」: 種類 `MENU_PICK`（メニューで選ぶまで）・`MENU_NONE`（何も選ばずに閉じた）・`DOCK_FIRST`（開いたドックを使うまで）・`DOCK_NONE`（使わずに閉じた）・`DLG_OK`（ダイアログを OK で閉じるまで）・`DLG_CANCEL`（OK 以外で閉じた）、幅 `5S`・`30S`・`2M`・`5M`・`LONG`（5 分超）。ほかに `HELP_FROM`・`HELP_PAGE`・`HELP_FIND`・`HELP_MISS`・`ERROR`。**必須** | `place` |
| `USE_COUNT` | 回数 | `Integer` | その間に使った回数（`SHOWN` は表示した回数、`START` は起動した回数、迷い・ヘルプ・エラーの行はその回数）。**必須** | `count` |
| `USE_MINUTES` | 時間（分） | `Double` | `SHOWN` はドックを表示していた分、`START` は MIKAGE を起動していた分、迷いの行は待った分（`LONG` は 0。ほかは 0） | `minutes` |
| `PLUGIN_VERSION` | プラグインの版 | `String(32)` | プラグインの版（画面を変えた前後を比べる） | `version` |
| `SEND_ID` | 送信ID | `String(32)` | 一度に送った行の ID（送り直しで二重に数えないため） | `send` |

### `TBL_BUILDING_OPENING`（開口部）

見通し（[撮像計画の見通し](../features/plan.md#見通し開口部すき間から中が見える回)）の口: 扉・窓・軒下・すき間など、建物の中や軒下が見える開いたところ（2026-11-29 に追加）。形状は壁に沿った 2 点のライン（口の幅。WGS 84 でも投影座標でもよい）、向きは口が外へ向く方位。ドック「見通し」で「口を描く」（壁に沿って両端、最後に外側をクリック）か、3D の建物の穴（LOD3 の扉・窓）を選んで「口を保存」で足す。計画担当と判読担当が足し・直し・消し、開閉を変える（`sight.edit`）。ドック「建物」は選んだ建物の口を並べる。`buildings.openings`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `OPENING_ID` | 開口部ID | `String(64)` | ID（UUID）。**必須** | `id` |
| `OPENING_NAME` | 口の名前 | `String(255)` | 口の名前（「倉庫の東の軒下」） | `name` |
| `OPENING_KIND` | 口の種類 | `String(16)` | `扉`・`窓`・`軒下`・`すき間`・`その他` | `kind` |
| `BUILDING_ID` | 建物ID | `String(64)` | 口のある建物（`TBL_BUILDING` の `BUILDING_ID`）。空なら口の中点を含むか、1 m 以内の壁の建物 | `building` |
| `FACING_AZIMUTH` | 口の向き | `Double` | 口が外へ向く方位（度。北 0・東 90）。**必須** | `facing` |
| `BOTTOM_HEIGHT_M` | 下端の高さ（m） | `Double` | 口の下端の地面からの高さ（空は 0） | `bottom` |
| `TOP_HEIGHT_M` | 上端の高さ（m） | `Double` | 口の上端の地面からの高さ。**必須** | `top` |
| `OPEN_STATE` | 開閉 | `String(8)` | `開`・`閉`・`不明`（最後に確かめたとき。`閉` ならドックに出す） | `state` |
| `STATE_DATE` | 開閉の確認日時 | `Date` | 開閉を確かめた日時（ドックで開閉を変えると今） | `stateDate` |
| `STATE_SOURCE` | 開閉の確認のもと | `String(255)` | 何で確かめたか（画像 ID・現地の報告など） | `stateSource` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_SIGHT_TARGET`（見通しの対象）

見通しで中を見たい点（2026-11-29 に追加）。ドック「見通し」の「対象」で保存し、選ぶと名前・点・高さ・口・遮蔽物を入れる。臨時依頼の備考の 1 行目に `見通しの対象: <TARGET_ID>` と書く（撮像依頼台帳は変えない）。なければ対象はその PC にだけ保存する。`sight.targets`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `TARGET_ID` | 対象ID | `String(64)` | ID（UUID）。**必須** | `id` |
| `TARGET_NAME` | 対象名 | `String(255)` | 名前（依頼の名前にもなる）。**必須** | `name` |
| `TARGET_HEIGHT_M` | 点の高さ（m） | `Double` | 見たい点の地面からの高さ | `height` |
| `OPENING_ID` | 開口部ID | `String(64)` | 見る口（`TBL_BUILDING_OPENING` の `OPENING_ID`。空は口なし） | `opening` |
| `BLOCK_DISTANCE_M` | 遮蔽物の距離（m） | `Double` | 建物がないときに入れる、口の前の遮蔽物までの距離 | `blockDistance` |
| `BLOCK_HEIGHT_M` | 遮蔽物の高さ（m） | `Double` | その遮蔽物の高さ | `blockHeight` |
| `NAMED_AREA_ID` | 地名の管理番号 | `String(255)` | 対象の地名（`TBL_NAMED_AREA` の `NAMED_AREA_ID`。保存するとき点のある建物の最初の紐付けから入れる） | `namedArea` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_BUILDING`（建物台帳）

建物台帳（2026-11-29 に追加。tsudo「今の見通しに限った建物じゃなくて、ミカゲとして汎用的に建物を管理したい」）。1 棟 1 行で、ほかの表（3D・口・地名の紐付け・変更記録・観測記録）は `BUILDING_ID` でこの表を指す。ドック「建物」で探す・直す・外形を描く（計画担当と判読担当）。直した属性は `MANUAL_FIELDS` に名前が入り、変更は 1 属性 1 行で [`TBL_BUILDING_CHANGE`](#tbl_building_change建物の変更記録) に残る（今の値はこの表だけ読めばわかる）。取り込みスクリプト（`tools/arcgis/import_buildings.py`）は `MANUAL_FIELDS` にある属性を上書きしない。見通しは、点のまわり（`sight.radius`、既定 300 m）の建物で屋根の形（`ROOF_SHAPE`）のあるものをその形と高さ・軒・棟の向きから作り（扉・窓は `TBL_BUILDING_OPENING` の口を壁の穴にする。3D の行は使わない）、屋根の形も 3D もないものを高さまでの箱にし、`解体済み` の建物を除き、3D の高さが台帳の高さと違う建物は軒と屋根をその差だけ上げ下げする。`buildings`（URL か `{ "url", "fields", "where", "threeD", "areaLinks", "changes", "openings", "viewWidth", "notice" }`、既定は下の名前）。OSM から作るなら `tools/osm_buildings.html` と `tools/arcgis/import_buildings.py`（[OSM の建物を取り込む](../arcgis-setup.md#osm-の建物を取り込む建物台帳見通し)）、PLATEAU（国の 3D 都市モデル）からは `import_buildings.py --plateau`（[PLATEAU の建物を取り込む](../arcgis-setup.md#plateau-の建物を取り込む建物台帳見通し)。`SOURCE` は「PLATEAU 千代田区 2024年度」、`BASE_ELEVATION` は T.P. の標高。`SOURCE` が「PLATEAU」で始まる建物は OSM の取り込みで上書きしない）。以前の `TBL_BUILDING_FOOTPRINT` はこの表に置き換えた。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `BUILDING_ID` | 建物ID | `String(64)` | 建物の ID（3D・口・地名の紐付け・変更記録と同じ ID。OSM からは `OSM-w123`、プラグインで足した建物は `BLD-` で始まる）。**必須** | `id` |
| `BUILDING_NAME` | 建物名 | `String(255)` | 建物の名前 | `name` |
| `CATEGORY_ID` | 用途（カテゴリー） | `String(64)` | 用途。地名と同じカテゴリーの表（[`TBL_AREA_CATEGORY`](#tbl_area_category地域のカテゴリー)）の `CATEGORY_ID`（tsudo 2026-11-29「ネームドエリアの分類と同じソース」）。取り込みは OSM の `building` の値（`hangar` など）と英語名（`CATEGORY_NAME_EN`）が同じカテゴリーを入れる | `category` |
| `BUILDING_STATE` | 状態 | `String(16)` | `使用中`・`建設中`・`解体済み`・`不明`（空も）。`解体済み` は見通しの窓に入れない | `state` |
| `STATE_DATE` | 状態の確認日 | `Date` | 状態を最後に確かめた日（画像の撮像日など） | `stateDate` |
| `HEIGHT_M` | 高さ（m） | `Double` | 地面からいちばん高いところまで（3D のない建物は屋根を平らにこの高さとして扱う）。見通しで箱にするには必須 | `height` |
| `EAVE_HEIGHT_M` | 軒の高さ（m） | `Double` | 軒の高さ（空は高さと同じ） | `eave` |
| `LEVELS` | 階数 | `SmallInteger` | 地上の階数 | `levels` |
| `BASE_ELEVATION` | 地面の標高（m） | `Double` | 建物の地面の標高（3D の Z と同じ基準。空は点の地面と同じ） | `base` |
| `HEIGHT_SOURCE` | 高さのもと | `String(255)` | 高さを何で知ったか（「OSM（高さは階数から推定）」「判読（影の長さ）」「現地の資料」など） | `heightSource` |
| `MANUAL_FIELDS` | 手で直した項目 | `String(255)` | 手で直した属性の名前（`HEIGHT_M,CATEGORY_ID` のようにカンマ区切り、外形は `SHAPE`）。取り込みはここにある属性を上書きしない。ドックの「出典の値に戻す」で外す | `manual` |
| `SOURCE` | 出典 | `String(255)` | どこから作ったか（OpenStreetMap・図面・現地など） | `source` |
| `SOURCE_DATE` | 出典の日付 | `Date` | 出典の日付 | `sourceDate` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |
| `ROOF_SHAPE` | 屋根の形 | `String(16)` | `陸屋根`・`切妻`・`寄棟`・`方形`・`片流れ`・`かまぼこ`（2026-11-30 に追加）。空は形なし（3D があれば 3D、なければ箱）。入っていれば見通しはこの形と高さ（棟）・軒の高さ・棟の向きから立体を作る。陸屋根のほかは高さが要る | `roofShape` |
| `ROOF_DIRECTION` | 棟の向き（度） | `Double` | 棟の向き（北から時計回り、0 以上 360 未満。2026-11-30 に追加）。片流れは低いほうの向き。空は外形を囲むいちばん小さい長方形の長い辺の向き（片流れは長い辺の片側へ下がる） | `roofDirection` |

### `TBL_BUILDING_3D`（建物の 3D）

建物の 3D（マルチパッチ、2026-11-29 に追加）。LOD1（箱）・LOD2（屋根の形）・LOD3（扉・窓）。プラグインは読み（`returnZ=true`、`multipatchOption=stripMaterials`。答えないサーバーには付けずに聞き直す）、計画担当と判読担当がドック「建物」の「立体の編集」で保存すると、台帳の数値と口から作った形を書く（2026-11-30 から。tsudo のカード「プラグインからも書く」）: その建物の行の 1 つを直して（`applyEdits` の更新）ほかの行は消し、行がなければ足す。`SOURCE` は「MIKAGE（数値から）」、`LOD` は 1〜3、`BASE_ELEVATION` は台帳の地面の標高（空は 0）、`SOURCE_DATE` は保存した日時、形は Z つきのマルチパッチ（面のリング、WGS84、Z は地面の標高＋足もとからの高さ）。書くのはサービスが受けるときだけ（レイヤーがマルチパッチ、`capabilities` に Create・Update か Editing がある、`allowGeometryUpdates` が false でない、`BUILDING_ID` がある）。受けないときやサーバーが断ったときは、台帳の数値と口だけ保存して理由を出す。そのときは ArcGIS Pro の `import_buildings.py --from-ledger` で台帳の数値から 3D を作り直す（[台帳の数値から 3D を作り直す](../arcgis-setup.md#台帳の数値から-3d-を作り直すarcgis-pro)）。書き込みの表になったので、`create_tables.py` をもう一度実行すると作成者・更新者の 4 属性と編集の権限が付く（サービスで編集を有効にして公開し直す）。ArcGIS Pro・OSM の取り込みで作った行（`SOURCE` が「MIKAGE」で始まらない）のある建物を「立体の編集」で保存するときは、置き換えるか台帳の高さだけ保存するかを聞く。ArcGIS のサーバーは `multipatchOption=stripMaterials` の問い合わせに形を `binaryPatches`（Esri のシェープの形式を zlib で圧縮して base64 にしたもの）で返すので、それを読む（2026-12-06 から。前は読めずに台帳の外形と高さの箱で描いていた。tsudo「ArcGISのシーンで見るとちゃんとボコボコしてるやつが平らに」。オプションなしでは上から見た平らな外形（z は 0）が返る）。中身は面のリング（外側のリングの次の、同じ面の中のリングは穴）でも三角形の面（同じ平面の三角形をつないで穴のある面に戻す。6 万個を超えるモデルは三角形のまま）でも読む。行はあるのに形を読めないときは、ドック「建物」の立体タブの形状の出典に「3D の表に行はあるが、形は読み込み不可」と出る。**LOD3 の扉・窓は壁の穴（内側のリング）にする**: ドックの「口」に「3D の穴」として出て、選ぶとその向き・幅・高さで窓を作り、「口を保存」で `TBL_BUILDING_OPENING` に足せる。地面まで届く扉は壁のリングの切り欠きではなく穴にする（下端を 0.1 m ほど上げる）。Z は標高（`BASE_ELEVATION` と同じ基準）でも建物の足もとからの高さ（0 から）でもよい。台帳（`TBL_BUILDING`）の高さが 3D の高さと違う建物は、見通しで軒と屋根をその差だけ上げ下げする（屋根の形と壁の穴はそのまま）。ドック「建物」の立体タブと 3D マップは、ほかで作った 3D（`SOURCE` が「MIKAGE」で始まらない）をそのまま描き、高さの違いを文字で出す（2026-12-06 から）。OBJ・glTF・IFC などのモデルは [外部の 3D モデルを 3D の表に入れる](../arcgis-setup.md#外部の-3d-モデルを-3d-の表に入れるarcgis-pro)。台帳に屋根の形（`ROOF_SHAPE`）が入っている建物は、3D の行を使わず台帳の数値から形を作る。`buildings.threeD`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。OSM から作るなら [OSM の建物を取り込む](../arcgis-setup.md#osm-の建物を取り込む建物台帳見通し)（扉は穴と `TBL_BUILDING_OPENING` の両方に入り、ドックには開閉のある口として 1 つだけ出る）。PLATEAU からは [PLATEAU の建物を取り込む](../arcgis-setup.md#plateau-の建物を取り込む建物台帳見通し)（Z は T.P. の標高。LOD3 の扉・窓は壁の切り欠き・穴と `TBL_BUILDING_OPENING` の口）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `BUILDING_3D_ID` | 3D ID | `String(64)` | 3D の行の ID（同じ建物の行が 2 つ以上になることがあるので `BUILDING_ID` とは別）（`B3D-000001`。[識別符号](#識別符号)） |  |
| `BUILDING_ID` | 建物ID | `String(64)` | 建物の ID。**必須** | `id` |
| `BUILDING_NAME` | 建物名 | `String(255)` | 建物の名前 | `name` |
| `LOD` | 詳細度 | `SmallInteger` | 1・2・3 | `lod` |
| `BASE_ELEVATION` | 地面の標高（m） | `Double` | 建物の地面の標高（空は Z のいちばん低いところ） | `base` |
| `SOURCE` | 出典 | `String(255)` | どこから作ったか | `source` |
| `SOURCE_DATE` | 出典の日付 | `Date` | 出典の日付 | `sourceDate` |

### `TBL_BUILDING_AREA_LINK`（建物と地名の紐付け）

建物とその地名・共有の関心地域（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）の紐付け（2026-11-29 に追加。tsudo「この地名にはこの建物が関連してるって情報がほしい」）。1 行が 1 棟 × 1 地域で、1 棟が複数の地域に入ってよい（港の中の基地など）。ドック「見通し」の「建物」に点のある建物の地域と、まわりの建物の地域ごとの棟数を出す。ドック「建物」の欄「地域」が選んだ建物の紐付けを出し、計画担当と判読担当が足す・直す・外す（2026-12-03 に書き込みのテーブルにした。tsudo「建物ドックに追加しよう。ジオメトリ的に関係があるところを簡単に紐付けられるように。ただ、重なってなくてもできるようにして」）。建物の外形から近い地域（既定 500 m まで）を距離つきで出し、建物の中心が入る地域を `所属`、ほかを `隣接` として勧める。「地域にまとめて紐付け…」は 1 つの地域の中と周りの建物をまとめて紐付ける。`buildings.areaLinks`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。

取り込みスクリプト（`tools/arcgis/import_buildings.py`）とのすみ分け: スクリプトは建物の中心が入る地域に `SOURCE`「建物の取り込み（自動）」の `所属` を作り、次の取り込みでは自分の行だけを入れ替える（同じ建物と地域の行がほかにあれば作らない）。プラグインで足した・直した行は `SOURCE`「手で紐付け」になり、取り込みで消えない。取り込みが作った紐付けをプラグインで外すと、その行は `LINK_KIND` が `外した` の行として残り（紐付けとしては読まない）、次の取り込みで作り直されない。同じ地域にもう一度紐付けると、その行が紐付けに戻る。

2026-12-03 より前に作ったテーブルには作成者・更新者の 4 属性がない。`tools/arcgis/create_tables.py --grant-edit …` をもう一度流して 4 属性と編集の権限を足し、サービスで編集（追加・更新・削除）を有効にする。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `BUILDING_ID` | 建物ID | `String(64)` | 建物の ID（`TBL_BUILDING` の `BUILDING_ID`）。**必須** | `building` |
| `NAMED_AREA_ID` | 地名の管理番号 | `String(255)` | 地名の管理番号。**必須** | `namedArea` |
| `LINK_KIND` | 関係 | `String(16)` | `所属`（その地域の施設の建物）・`隣接`（隣にある）・`関連`（そのほか。空も）。`外した` は取り込みが作った紐付けを外した印（紐付けではない） | `kind` |
| `SOURCE` | 出典 | `String(255)` | 誰が作ったか: `建物の取り込み（自動）`（取り込みスクリプト）・`手で紐付け`（プラグイン）など | `source` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_BUILDING_CHANGE`（建物の変更記録）

建物台帳の変更記録（2026-11-29 に追加）。ドック「建物」で直すと、変えた属性ごとに 1 行足す（行を足すだけ。直さない・消さない）。取り込みスクリプトも、値を変えた属性を「取り込み（…）」の確認のもとで足す。誰がいつは作成者・作成日時（編集の記録の 4 属性）。外形を変えた行（`FIELD_NAME` が `SHAPE`）と建物を削除した行（`DELETED`）は、前の外形を形に持つ（「出典の値に戻す」で戻せる）。ほかの行の形は空。`buildings.changes`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CHANGE_ID` | 変更ID | `String(64)` | 変更の ID（UUID） | `id` |
| `BUILDING_ID` | 建物ID | `String(64)` | 変えた建物の `BUILDING_ID`。**必須** | `building` |
| `FIELD_NAME` | 項目 | `String(64)` | 変えた属性の名前（`HEIGHT_M` など）か、`SHAPE`（外形）・`ADDED`（追加）・`DELETED`（削除）。**必須** | `field` |
| `OLD_VALUE` | 前の値 | `String(2000)` | 変える前の値（数は小数 2 桁まで、日付は `2026-11-29`、外形は「面積 1,234 m²・頂点 12」） | `old` |
| `NEW_VALUE` | 新しい値 | `String(2000)` | 変えたあとの値 | `new` |
| `CHANGE_SOURCE` | 確認のもと | `String(255)` | 何で確かめたか（画像名・資料名。取り込みは「取り込み（OSM 2026-11-29）」、戻したときは「出典の値に戻す」） | `source` |
| `IMAGE_ID` | 確認した画像 | `String(255)` | 確かめた画像の ID（空でもよい） | `image` |

### `TBL_ORGANIZATION`（組織台帳）

相手方の組織（部隊・機関・企業・団体など）の台帳（2026-11-30 に追加。tsudo「組織を管理したい。モノがどこ所属とか、ネームドエリアがどの組織と関係あるか、建物もそう」）。1 組織 1 行、形状なし。`PARENT_ID` で木にする（海軍 ▸ 艦隊 ▸ 護衛隊群 ▸ 護衛隊）。ドック「組織」で探す・足す・直す（全員。地名と同じ）。紐付け（[`TBL_ORG_LINK`](#tbl_org_link組織の紐付け)）か下位の組織がある組織は削除できない（解散・改編で今はないなら `ACTIVE` を 0 に。紐付けは残る）。自分たちの部署（チーム・担当）や「共有の関心地域」とは別のもの。プラグインが書くので作成者・更新者の 4 属性も置き、サービスで編集を許可する（`tools/arcgis/create_tables.py --grant-edit`）。`organizations`（URL か `{ "url", "fields", "where", "links" }`、既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `ORG_ID` | 組織ID | `String(64)` | 組織の ID（`ORG-1A2B3C4D`。プラグインが付け、名前を変えても変えない。紐付けはこの ID で組織を指す）。**必須** | `id` |
| `ORG_NAME` | 組織名 | `String(255)` | 組織の名前。**必須** | `name` |
| `ORG_NAME_EN` | 組織名（英語） | `String(255)` | 英語の名前 | `nameEn` |
| `NAME_KANA` | よみがな | `String(255)` | ひらがなの読み（並べ替えと検索） | `kana` |
| `NAME_ALIAS` | 別名 | `String(1000)` | 略称・旧名・英略号（カンマか読点で区切っていくつでも。検索に使う） | `alias` |
| `PARENT_ID` | 上位の組織 | `String(64)` | 上位の組織の `ORG_ID`（空はいちばん上） | `parent` |
| `ORG_KIND` | 種類 | `String(64)` | 軍・政府機関・企業・団体など（入力は使われている値を候補に出す） | `kind` |
| `COUNTRY_CODE` | 国 | `String(8)` | 国コード（[`TBL_COUNTRY`](#tbl_country国) の `COUNTRY_CODE`） | `country` |
| `ACTIVE` | 有効 | `SmallInteger` | 0 は解散・改編で今はない組織（紐付けは残る。新しい紐付けには選べない）。空・1 は有効 | `active` |
| `SORT_ORDER` | 表示順 | `Integer` | 同じ上位の中での順（小さいほど先。空は後ろでよみがな順） | `order` |
| `NOTE` | メモ | `String(4000)` | メモ | `note` |

### `TBL_ORG_LINK`（組織の紐付け）

組織と項目の紐付け（2026-11-30 に追加）。1 行が 1 組織 × 1 項目で、関係・いつから・いつまでを持つ。1 つの項目に何行あってもよい（2 つの部隊が使う基地、所属替えした艦の前の所属）。所属替えは前の行の `END_AT` を入れて新しい行を足す（上書きしない）。項目の側の「組織」欄（分類体系の編集の個体、観測記録の「この対象物の詳細」と記録、共有の関心地域の地域、ドック「建物」「イベント」「参考情報」）とドック「組織」で足す・直す・外す（全員）。観測記録の組織は、記録に直接付けたもの → 対象物 → 既知の個体の順で、撮像日時を含む紐付けで決まる（記録への直接の紐付けは例外のときだけ）。`organizations.links`（URL か `{ "url", "fields", "where" }`、既定は下の名前。なければ組織台帳だけで紐付けは使わない）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LINK_ID` | 紐付けID | `String(64)` | 紐付けの ID（UUID） | `id` |
| `ORG_ID` | 組織ID | `String(64)` | 組織の `ORG_ID`。**必須** | `org` |
| `ITEM_TYPE` | 項目の種類 | `String(16)` | `member`（分類の既知の個体）・`class`（分類。`CLASS_ID`、2026-12-02 から）・`thing`（対象物）・`observation`（観測記録）・`namedArea`（地名・共有の関心地域）・`building`（建物台帳の建物）・`event`（イベント）・`referenceInfo`（参考情報）。**必須** | `type` |
| `ITEM_ID` | 項目ID | `String(255)` | 個体の `MEMBER_ID`・対象物の `OBJECT_ID`・記録の `OBS_ID`・地名の `NAMED_AREA_ID`・`BUILDING_ID`・`EVENT_ID`・`INFO_ID`。**必須** | `item` |
| `ITEM_LABEL` | 項目名 | `String(255)` | 一覧に出す名前（紐付けたときの名前） | `label` |
| `LINK_KIND` | 関係 | `String(32)` | `所属`・`拠点`・`使用`・`管理`・`関与`・`発表元`・`対象`・`関連`（ほかの言葉でもよい） | `kind` |
| `START_AT` | いつから | `Date` | 関係の始まり（空は不明） | `start` |
| `END_AT` | いつまで | `Date` | 関係の終わり（その日まで含む。空は今も） | `end` |
| `SOURCE` | 出典 | `String(255)` | 何で知ったか | `source` |
| `NOTE` | メモ | `String(2000)` | メモ（推定の根拠など） | `note` |

### `TBL_OBS_PART`（観測記録の可動部）

観測記録の可動部（2026-12-01 に追加し、同日に作り直し。tsudo「対象の分類の平面図があって、可動部が選べて、そこがどういう状態かを記録できる」「地図上に表示できる必要はない」）。1 行が 1 記録の 1 可動部で、`OBS_ID` で [`TBL_OBSERVATION`](#tbl_observation観測記録) の記録につながる。形は持たない（テーブル）。可動部の定義（平面図・名前・状態の選択肢・回る部品・数値）は [`TBL_TAXONOMY`](#tbl_taxonomy分類体系) の `PART_PLAN`（個体が自分の平面図を持てば [`TBL_TAXONOMY_MEMBER`](#tbl_taxonomy_member分類の既知の個体) の `PART_PLAN`）。`observationStores[].parts`（URL か `{ "url", "fields" }`、既定は下の名前）。書かなければ可動部は記録しない（フォームに可動部の欄が出ない）。

- 記録を保存すると、その記録の行を足す・直す・消す（可動部の値が変わった行だけ）。記録を読むと、その記録の行も読む（`OBS_ID IN (…)` で 300 件ずつ）
- 記録の分類・状態などは持たない（記録の `KIND`・`CLASS_ID` を `OBS_ID` で結んで使う。分類の名前を変えても直す行がない）
- 何も記録しなかった可動部は行がない（「記録なし」。「不明」という値は持たない）。消失・不可の記録と、数量 2 以上の記録には可動部を持たない
- 記録を消すと（削除日時で印を付ける既定の消し方では）行は残る。行ごと消す設定（`softDelete: false`）では行も消す
- 行を保存できなかったとき（表がない・断られた）は、記録は保存して「可動部は保存不可（記録は保存）」と出す。もう一度保存すると足りない行が入る
- 2026-12-01 の最初の版（ライン、`DIRECTION`・`LENGTH_M`）で作った表は使わない。消して下の形で作り直す（[ArcGIS の準備](../arcgis-setup.md#観測記録に可動部の表を足す)）。形のある表でも読み書きはできる（形は書かない）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `OBS_ID` | 記録ID | `String(64)` | 記録の `OBS_ID`。**必須** | `recordId` |
| `PART_ID` | 可動部ID | `String(64)` | 可動部の ID（分類体系の `PART_PLAN` の部品の `id`。名前を変えても変わらない） | `partId` |
| `PART_NAME` | 可動部 | `String(100)` | 可動部の名前（記録したときの名前）。**必須** | `name` |
| `PART_STATE` | 状態 | `String(100)` | 状態（`開`・`閉`・`起立` など。空は記録なし） | `state` |
| `PART_ANGLE` | 角度 | `Double` | 回る部品の角度（度。対象物の前から時計回り、0〜360。90 は右、270 は左。空は記録なし） | `angle` |
| `PART_VALUE` | 数値 | `Double` | 可動部の数値（仰角など。名前と単位は分類体系の定義） | `value` |
| `PART_POS` | レール上の位置（%） | `Double` | 移動部品（門型クレーン・移動屋根など）の位置（レールの端から 0〜100%。端の名前・全長 m・定位置は分類体系の定義。空は記録なし）。無くても動く（位置だけ保存されない。2026-12-23 に追加） | `pos` |

### `TBL_OBS_REVIEW`（観測記録の確認）

観測記録の確認の流れ（2026-12-05 に追加。tsudo「データガバナンスの確立に向けた品質保証の機能（特に観測結果）」）。確認待ちの一覧（キュー）と、確認の記録を兼ねる。1 行が 1 件の確認で、`RECORD_IDS` の記録（[`TBL_OBSERVATION`](#tbl_observation観測記録) の `OBS_ID`）を見る。形は持たない（テーブル。地域の範囲は `AREA_SHAPE` に JSON で）。`observationStores[].reviews`（URL か `{ "url", "fields", "areaWhere", "clusterMeters", "bufferMeters", "skipKinds" }`。[設定ファイル](config-file.md#項目の一覧)）。だれの記録を確認に回すかは [`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `DOUBLE_CHECK`（2026-12-07 から。前の `skipRecorders` は使わない）。書かなければ確認の流れは使わない（担当の「完了」で記録の状態は変わらない）。

- 作り方と本番の移行（前からある記録を確認済みにする）は [観測記録の確認の流れを入れる](../arcgis-setup.md#観測記録の確認の流れを入れる)
- 確認は画像 × 地域ごと。その画像のその地域に記録した全員の担当が完了したとき 1 行できる（目先の画像だけを確認する。tsudo 2026-12-05「外因（モノの統合や、判明による書き換え、遡った修正）は確認に回す必要ない」）。自分が担当している画像で確認済みの記録を直したときは、記録を作業中に戻し、その担当の完了でこの行に入る。担当していない画像の確認済みの記録の直し、削除、対象物の統合、同定で種別を書き換えたときは行を作らず、記録は確認済みのまま（だれがしたかは監査ログに残る）
- 地域は `areaWhere` の地名（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）のうち記録を含むいちばん小さいもの（`AREA_ID` はその管理番号）。どの地名にも入らない記録は `clusterMeters` 以内で寄せた仮想の地域（`VA-` と 8 文字の ID。範囲は寄せた記録の外接矩形を `bufferMeters` 広げたもの）。外部判読の取り込みは判読システム × 画像ごと（`AREA_ID` は `system:〈名前〉`）
- 差し戻した確認を直して出し直すと、新しい行を足して `PREVIOUS_ID` に前の行の `REVIEW_ID` を入れる（前の行は `差し戻し` のまま残る）
- 行は消さない（確認の記録）。確認待ちの一覧は `STATE IN ('確認待ち','確認中')` で読む

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `REVIEW_ID` | 確認ID | `String(64)` | 確認の ID（UUID）。**必須** | `id` |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像の ID（記録の `IMAGE_ID`） | `imageId` |
| `IMAGE_NAME` | 画像名 | `String(255)` | 画像の名前 | `imageName` |
| `AREA_ID` | 地域ID | `String(255)` | 地域: 地名の管理番号（なければ名前）、仮想の地域は `VA-…`、外部判読は `system:〈名前〉` | `areaId` |
| `AREA_NAME` | 地域名 | `String(255)` | 地域の名前（仮想の地域は「仮想地域（〈対象物の名前〉 付近）」） | `areaName` |
| `AREA_SHAPE` | 地域の範囲 | `String(4000)` | 仮想の地域の範囲（経度緯度の点の JSON 配列）。あとの記録が同じ仮想の地域に入るかをこれで決める。地名の地域は空 | `areaShape` |
| `SUBJECT_USER` | 対象者 | `String(1000)` | 確認される人（その地域に記録した人。複数は `,` で区切る） | `subject` |
| `STATE` | 状態 | `String(20)` | `確認待ち`・`確認中`・`確認済み`・`差し戻し`。**必須** | `state` |
| `SUBMITTED_AT` | 確認待ちの日時 | `Date` | 確認待ちになった日時 | `submittedAt` |
| `REVIEWER` | 確認者 | `String(255)` | 確認した（している）人 | `reviewer` |
| `TAKEN_AT` | 確認の開始日時 | `Date` | 「確認する」を押した日時 | `takenAt` |
| `DONE_AT` | 確認の終了日時 | `Date` | 確認済み・差し戻しにした日時 | `doneAt` |
| `RECORD_IDS` | 記録ID | `String(4000)` | 確認する記録の `OBS_ID`（`,` で区切る） | `records` |
| `FINDINGS` | 指摘 | `String(4000)` | 確認者の記録ごとの指摘（記録 ID ごとの JSON） | `findings` |
| `CHECK_NOTES` | 点検の結果 | `String(1000)` | 完了のときの点検の結果（`点検: 注意なし` など） | `checkNotes` |
| `NOTE` | メモ | `String(2000)` | 確認者のメモ（差し戻しの理由は必須） | `note` |
| `PREVIOUS_ID` | 前の確認ID | `String(1000)` | 差し戻した前の確認の `REVIEW_ID`（`,` で区切る）。最初の確認は空 | `previous` |
| `SELF_REVIEW` | 本人の確認 | `SmallInteger` | 確認者が対象者のひとりなら 1（注意を出して確認した）。ほかは 0 | `selfReview` |

### `TBL_NAMED_AREA_LIST`（管理番号リスト）

地名・共有の関心地域（[`TBL_NAMED_AREA`](#tbl_named_area地名のポリゴン)）の管理番号を並べたリスト（2026-12-04 に追加。tsudo「画像カタログなんだけど、検索時、ネームドエリアから事前に作った管理番号のリストを条件に検索する範囲モードがほしいな」）。1 行が 1 リストで、中身（管理番号）は [`TBL_NAMED_AREA_LIST_ITEM`](#tbl_named_area_list_item管理番号リストの中身) に 1 番号 1 行で置く。形は持たない（テーブル）。メニュー「基礎情報 ▸ 管理番号リスト…」で作る・直す（全員）。画像カタログの範囲「管理番号リスト」で、リストの地域すべてに掛かる画像をまとめて検索し、画像ごとに掛かる地域とその評価を出す。`namedAreas.lists`（URL か `{ "url", "fields", "where" }`、既定は下の名前。`listItems` と両方書く）。プラグインが書くので作成者・更新者の 4 属性も置き、サービスで編集を許可する（`tools/arcgis/create_tables.py --grant-edit`）。

- 公開範囲（`SHARE_LEVEL`）: `全員`（利用者すべてが見て使え、名前・中身を変えられる）・`チーム`（`TEAM_NAME` のチーム（[`TBL_REQUEST_GROUP`](#tbl_request_groupチーム)）のメンバーと作成者。選べるのは自分が入っているグループだけ）・`個人`（作成者だけ）。空は `全員` として読む
- 公開範囲の変更とリストの削除は作成者（`OWNER_USER`）だけ。見えるかどうかはプラグインが読み分けるだけで、サービスの権限ではない（表を読める人は全行を読める）

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LIST_ID` | リストID | `String(64)` | リストの ID（UUID）。中身の表とつなぐ。**必須** | `id` |
| `LIST_NAME` | リスト名 | `String(255)` | 名前（見えるリストの中で重ならない）。**必須** | `name` |
| `SHARE_LEVEL` | 公開範囲 | `String(16)` | `全員`・`チーム`・`個人` | `share` |
| `TEAM_NAME` | チーム | `String(255)` | 公開範囲が `チーム` のときのチームの名前（`GROUP_NAME`） | `team` |
| `TEAM_ID` | チームID | `String(64)` | `TEAM_NAME` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `teamId` |
| `OWNER_USER` | 作成者 | `String(255)` | 作った人の利用者名（`editTracking` の利用者名。公開範囲と削除はこの人だけ）。**必須** | `owner` |
| `NOTE` | メモ | `String(1000)` | メモ（何のリストか） | `note` |

### `TBL_NAMED_AREA_LIST_ITEM`（管理番号リストの中身）

管理番号リストの中身（2026-12-04 に追加）。1 行が 1 リストの 1 管理番号で、`LIST_ID` で [`TBL_NAMED_AREA_LIST`](#tbl_named_area_list管理番号リスト) につながる。形は持たない（テーブル）。リストを保存するたびに、その `LIST_ID` の行を読み直し、外した番号の行を消し、足した番号の行を足し、並びが変わった行の `SORT_ORDER` を直す。`namedAreas.listItems`（URL か `{ "url", "fields", "where" }`）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LIST_ID` | リストID | `String(64)` | リストの `LIST_ID`。**必須** | `list` |
| `NAMED_AREA_ID` | 地名の管理番号 | `String(255)` | 地名・共有の関心地域の `NAMED_AREA_ID`（大文字・小文字は区別しない）。**必須** | `areaId` |
| `SORT_ORDER` | 並び順 | `Integer` | リストの中の順（1 から。画像カタログで画像の下に並ぶ地域の順） | `order` |

### `TBL_REQUEST_APPROVAL`（撮像依頼の承認の記録）

撮像依頼の承認制（2026-12-05 に追加。tsudo「各組織の現場の末端の人が依頼を申請して、それぞれのまとめ役が調整承認」）の記録。1 行が依頼への 1 操作。プラグインは行を足すだけで、変えも消しもしない。依頼の入力画面（差し戻し・却下の理由、まとめ役が直した項目）と「依頼の承認…」（前の承認からの変更）で読む。テーブルがなくても承認はできるが、記録が残らず、差し戻し・却下（理由が要る）はできない。`requestStores[].approvals`（属性名が違えば `requestStores[].approvalFields`、既定は下の名前）。プラグインが書くので作成者・更新者の 4 属性も置き、サービスで追加を許可する（`tools/arcgis/create_tables.py --grant-edit`）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `APPROVAL_ID` | 記録ID | `String(64)` | 記録の ID（UUID） | `id` |
| `REQ_ID` | 依頼ID | `String(64)` | 依頼の `REQ_ID`。**必須** | `requestId` |
| `REQ_NAME` | 依頼の名称 | `String(255)` | そのときの依頼の名称 | `name` |
| `REQUEST_GROUP` | チーム | `String(255)` | そのときのチーム | `group` |
| `TEAM_ID` | チームID | `String(64)` | `REQUEST_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `groupId` |
| `ACTION` | 操作 | `String(32)` | `申請`・`出し直し`・`調整`（まとめ役が直した）・`承認`・`差し戻し`・`却下`・`取り下げ`・`停止`・`再開`・`まとめ役の依頼`（まとめ役が出してそのまま有効）・`自動`（地域の形に合わせる・撮像済みで完了。承認はそのまま） | `action` |
| `ACTOR` | 操作した人 | `String(255)` | ユーザー名（`自動` は空） | `actor` |
| `ACTED_AT` | 操作日時 | `Date` | 操作した日時 | `at` |
| `NOTE` | 理由・メモ | `String(1000)` | 差し戻し・却下の理由（申請者のフォームに出る）、`承認後の変更` など | `note` |
| `CHANGES` | 変更した項目 | `String(4000)` | 直した項目の前後（JSON。`{"優先度": ["中（500）", "高（300）"]}`） | `changes` |

### `TBL_IMAGE_JOIN`（結合画像）

[結合画像](../features/images.md#結合画像結合して開くimagejoins)のシーン 1 つで 1 行（2026-12-09 に追加）。連続で撮って画像カタログでは別々のレコードに分かれたシーンを、1 枚の画像として観測記録にするための組。画像カタログの「結合して開く」で書き、「結合を解除」で組の行を消す。画像カタログで検索したときと画像を開くたびに画像 ID で読み、どのシーンを開いても結合画像としてまとめて開く。1 つのシーンは 1 つの結合画像にだけ入る。`imageJoins`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。設定がないときは、その PC にだけ残す（ほかの人には効かない）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `JOIN_ID` | 結合画像ID | `String(255)` | 結合画像の ID（先頭のシーン ＝ 撮像日時が最も早いシーンの画像 ID。観測記録の `IMAGE_ID` になる）。**必須** | `joinId` |
| `IMAGE_ID` | 画像ID | `String(255)` | シーンの画像カタログの画像 ID。**必須** | `imageId` |
| `SORT_ORDER` | 順番 | `Integer` | シーンの順番（1 が先頭） | `order` |

### `TBL_USERS`（利用者）

一人ひとりの行（2026-12-09 に追加。[利用者の表](../features/screen.md#利用者の表users)）。1 人 1 行で、人に付く値を置く（今は主たるチームと記録者名。担当は[ポータルのグループ](../features/screen.md#担当のグループ)で、この表には置かない）。各自が「担当と個人設定…」などで選ぶと、自分の行のその項目を書き換える（行がなければ足す。空にした項目は空の値）。起動するたびに自分の行を読み、観測記録の担当を完了するときに全員の行を読んで二重確認を決める。管理者がこの表を直接直してもよい。1 人に行が 2 つ以上あるときは、いちばん古い行（`OBJECTID` が小さい行）を使い、次に本人が選び直したときにほかの行を消す。`users`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。設定がないときは、その PC にだけ残す（ほかの人の記録の二重確認には効かない）。人に付く値を増やすときは列を足す。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `USER_NAME` | 利用者名 | `String(255)` | ユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ。既定は環境変数 `USERNAME`。大文字・小文字は区別しない）。**必須** | `user` |
| `PRIMARY_TEAM` | 主たるチーム | `String(255)` | チームの名前（[`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `GROUP_NAME`。大文字・小文字と前後の空白は区別しない）。空は決めていない | `team` |
| `PRIMARY_TEAM_ID` | 主たるチームID | `String(64)` | `PRIMARY_TEAM` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `teamId` |
| `RECORDER_NAME` | 記録者名 | `String(255)` | 観測記録に付ける名前。空はユーザー名 | `recorder` |
| `EMAIL` | メールアドレス | `String(255)` | [通知のメール](../features/tickets.md#通知のメールnoticesmail)の宛先（2026-12-28 に追加。管理者が入れる。空なら設定ファイルの `notices.mail.address` の形） | `email` |
| `NOTICE_READ_AT` | 通知を読んだ日時 | `Date` | 自分あての通知をどこまで読んだか（2026-12-28 に追加。MIKAGE が書く。チケットの通知は [`TBL_TICKET_WATCH`](#tbl_ticket_watchチケットのウォッチ) の `READ_AT`） | `noticeReadAt` |

### `TBL_IMAGE_JOIN_RULE`（結合ルール）

分割されたシーンを自動で[結合画像](../features/images.md#結合ルールimagejoinrules)にまとめるルール（2026-12-09 に追加。tsudo「合成ルールを先に定めて（撮像が同じで前のn文字が一致とか、同じ衛星で特定の値属性が連続とか）おくこともできたい」）。1 ルール 1 行。管理者がメニュー「基礎情報 ▸ 結合ルール…」で書き、チームごとに使うルールを [`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `JOIN_RULES` で選ぶ。画像カタログで検索したときと、画像を開くとき（5 分以上たっていれば）に読む。表を読めないときは、結合画像の表と同じく画像を開かない。`imageJoinRules`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。設定がないときは結合ルールを使わない。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `JOIN_RULE_ID` | 結合ルールID | `String(64)` | 結合ルールの ID（`JR-000001`。[識別符号](#識別符号)） | `id` |
| `RULE_NAME` | 名前 | `String(255)` | ルールの名前（チームの `JOIN_RULES` にこの名前が入る。大文字・小文字と前後の空白は区別しない）。**必須** | `name` |
| `CATALOG` | カタログ | `String(255)` | 当てる画像カタログ（`imageCatalogs[].label` か `group`）。空はすべてのカタログ | `catalog` |
| `SENSORS` | センサー | `String(1000)` | 当てるセンサー（カンマ区切り）。空はすべて | `sensors` |
| `SAME_KEYS` | 同じ属性 | `String(1000)` | 同じ撮像のシーンで同じになるもの（カンマ区切り）。`sensor`（センサー）・`id`（画像 ID）か画像カタログの属性名。「`id:20`」のように「`:文字数`」を付けると前のその文字数だけ比べる。**必須** | `same` |
| `CONSECUTIVE` | 連続する属性 | `String(255)` | シーンごとに決まった数ずつ増える属性（フレーム番号など）。入っていれば、隣のシーンとの差が `STEP` のときだけつなぐ。空は見ない | `consecutive` |
| `STEP` | 連続の差 | `Double` | `CONSECUTIVE` の差（空は 1） | `step` |
| `WITHIN_MIN` | 隣のシーンとの差（分） | `Double` | 撮像日時の順に並べて、前のシーンとの差がこの分以内ならつなぐ（空は 10、60 まで） | `within` |
| `OVERLAP_ONLY` | 範囲が重なるシーンだけ | `SmallInteger` | 1 なら、前のシーンと範囲（フットプリント）が重なる部分があるときだけつなぐ（接するだけ・範囲のないシーンはつながない）。空・0 は範囲を見ない（2026-12-09 に追加） | `overlap` |
| `ACTIVE` | 使用中 | `SmallInteger` | 0 なら使わない（チームが選んでいても）。空・1 は使う | `active` |
| `SORT_ORDER` | 順番 | `Integer` | 当てる順（小さいほど先）。1 つのシーンは先に当てたルールでまとまる | `order` |
| `NOTE` | メモ | `String(1000)` | ルールの説明 | `note` |

### `TBL_DASHBOARD`（ダッシュボード）

統合データ分析（ブラウザ）の[ダッシュボード](../features/analysis.md#ダッシュボード)（2026-12-17 に追加。tsudo「チャートとか、地図とかを保存して、組み合わせて、ArcGIS ダッシュボードみたいに1画面で可視化」「配置や構成はSDEに保存」）。1 ダッシュボード 1 行。パネルの並びと、それぞれの問い（SQL・SPARQL）・見せ方（表・グラフ・地図・数値・文字）・式（JavaScript）を `LAYOUT` に JSON で置く。結果の行は置かない（開いた人が自分のサインインで読み直す）。書くのは MIKAGE だけで（ページは MIKAGE に頼む。統合データ分析は ArcGIS へ `query` しか送らない）、変えられるのは作成者と、`SHARED_WITH` に「編集できる」で入れたチーム・人（2026-12-23 から。ほかの人は「複製」で自分のものにする）。共有の相手を変える・削除するのは作成者だけ。保存のたびに `REVISION` を 1 つ上げ、開いたあとにほかの画面で保存されていれば上書きしない（E301）。`dashboards`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。設定がないときは、ダッシュボードの画面に理由を出す。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `DASHBOARD_ID` | ダッシュボードID | `String(64)` | `DB-` と 8 文字（MIKAGE が決める。共有のリンク `http://127.0.0.1:<analysisPort>/dashboard/<ID>` に入る）。**必須** | `id` |
| `TITLE` | 題名 | `String(255)` | 一覧と画面の上に出す名前。**必須** | `title` |
| `DESCRIPTION` | 説明 | `String(1000)` | 一覧に出す説明 | `description` |
| `LAYOUT` | 構成 | `String(100000)` | パネルの並び・問い・見せ方・式・共通の条件の既定の値・自動更新の JSON（`{"format": "mikage-dashboard", "version": 1, …}`。[表示の上限](operations.md#ダッシュボードの表示の上限)のあるものは `format` が `mikage-dashboard-capped`）。`<`・`>`・`&` は `\u003c` などと書く（ArcGIS が HTML とみて断らないように。JSON として読めば元の文字）。長さを超える構成は保存しない（理由を出す）。**必須** | `layout` |
| `OWNER_USER` | 作成者 | `String(255)` | 作った人のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ。大文字・小文字は区別しない）。共有の相手を変える・作成者を変える・削除するのはこの人（作成者の変更は担当「管理者」も）。**必須** | `owner` |
| `SHARED` | 全員の一覧に表示 | `SmallInteger` | 1: 全員の一覧に出す、0: 作成者と共有した相手の一覧だけ（リンクを知っていれば誰でも開く）。空は 1 | `shared` |
| `REVISION` | 版 | `Integer` | 保存のたびに 1 つ上げる（ほかの画面の保存を上書きしないため） | `revision` |
| `SHARED_WITH` | 共有の相手 | `String(4000)` | 共有したチームと人の JSON（2026-12-23 に追加。`[{"team": "海上班", "teamId": "TEAM-000003", "role": "edit"}, {"user": "yamada", "role": "view"}]`。`team` は [`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `GROUP_NAME`、`teamId` はその `TEAM_ID`（あれば名前より優先。長さに収まらないときは入れない）で、上位のチームに共有すると下のチームの人も入る。`user` はユーザー名。`role` は `edit`: 編集できる、`view`: 見るだけ）。だれにも共有していなければ空。変えても `REVISION` は上げない。「チーム…」でチームの名前を変えると、ここの名前も変わる。列がないときは「共有…」に相手を選ぶ欄を出さない（前と同じく作成者だけが変更できる） | `members` |
| `PUBLISH_MODE` | 公開の仕方 | `String(16)` | `REVIEW`: 承認してから公開（2026-12-23 に追加。[ダッシュボード](../features/analysis.md#ダッシュボード)の「承認してから公開」）、空: 保存したらすぐ全員に反映。公開中の行に入れる | `mode` |
| `ASKED_BY` | 公開を申請した人 | `String(255)` | 確認用の行だけ: 「公開を申請」を押した人のユーザー名。申請のあとに確認用を保存すると空に戻る | `askedBy` |
| `ASKED_AT` | 公開の申請日時 | `Date` | 確認用の行だけ: 申請した日時 | `askedAt` |
| `RETURNED_BY` | 差し戻した人 | `String(255)` | 確認用の行だけ: 差し戻した人のユーザー名（入っていれば差し戻し、空で `ASKED_BY` があれば申請中）。もう一度申請すると空に戻る | `returnedBy` |
| `RETURNED_AT` | 差し戻し日時 | `Date` | 確認用の行だけ: 差し戻した日時 | `returnedAt` |
| `REVIEW_NOTE` | 申請のメモ・差し戻しの理由 | `String(1000)` | 確認用の行だけ: 申請のときのメモ（差し戻したあとは、その理由） | `note` |

「承認してから公開」のダッシュボードは、公開中の行（`DB-…`）のほかに、編集中の内容を持つ確認用の行を 1 つまで持つ。確認用の `DASHBOARD_ID` は、公開中の ID の `DB-` を `DR-` にしたもの（`DB-4K7Q2M9X` なら `DR-4K7Q2M9X`）。確認用の `OWNER_USER` は確認用を作った人、`SHARED` は 0 で、共有の相手と作成者は公開中の行のものを使う。公開すると、題名・説明・構成を公開中の行に写し（`REVISION` は 1 つ上がる）、確認用の行を消す。表を直接集計するときは `DASHBOARD_ID NOT LIKE 'DR-%'` で確認用を除く。`PUBLISH_MODE` から `REVIEW_NOTE` までの 6 列がそろうまで、「公開の仕方」は選べない。

### `TBL_IMAGE_DONE`（判読済み）

[新着画像](../features/images.md#新着画像ブラウザ)の「判読済み」（2026-12-18 に追加。tsudo「既読の機能、あれ自分用の進捗管理にも使いたいから、DB管理して、既読というより、履歴みたいに完了ボタン(担当とかぶるので文言は調整)」）。押した人と画像ごとに 1 行。もう一度押すと（取消）その人のその画像の行を消す。読むのは自分の行だけ（`DONE_USER` を大文字にして比べる）なので、どの PC でも同じ印が出る。書くのは MIKAGE だけ（ページは MIKAGE に頼む。統合データ分析は ArcGIS へ `query` しか送らない）。統合データ分析の SQL・ダッシュボードで、日・人・センサーごとの判読の数に使える。`imageDone`（URL か `{ "url", "fields", "where" }`、既定は下の名前）。設定がないときは、新着画像に「判読済み」のボタンを出さない。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `IMAGE_ID` | 画像ID | `String(255)` | 画像 ID（カタログが違っても同じ画像 ID は同じ画像）。**必須** | `imageId` |
| `CATALOG_NAME` | カタログ | `String(255)` | 押したときのカードのカタログの名前 | `catalog` |
| `SENSOR` | センサー | `String(255)` | 画像のセンサー | `sensor` |
| `IMAGE_TIME` | 撮像日時 | `Date` | 画像の撮像日時 | `imageTime` |
| `DONE_USER` | 判読者 | `String(255)` | 押した人のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ）。**必須** | `user` |
| `DONE_AT` | 判読済みの日時 | `Date` | 押した日時。**必須** | `at` |

### `TBL_QUOTA_SHARE`（チームの配分）

[年間撮像上限](#tbl_imaging_quota年間撮像上限)の 1 年をチームに分けた枚数（2026-12-19 に追加。tsudo「年間上限の調整: チームごとの残りを見ながら配分を移す」）。上限 × 年 × チームで 1 行。書くのは MIKAGE だけで、統合データ分析のダッシュボードの部品「年間撮像上限」（[docs/features/analysis.md](../features/analysis.md)）で設定・移す（担当は撮像計画の担当。ページは MIKAGE に頼む）。行のない年はチームに分けない（上限はチーム全体で、これまでどおり）。`requestStores[].quotaShares`（属性名が違えば `requestStores[].quotaShareFields`）。`requestStores[].quotas` も要る。

- **チームの使用** = その年の撮像（[`TBL_REQUEST_SHOT`](#tbl_request_shot撮像の範囲)）のうち、そのチームの撮像の撮像済み（数えない枚数を除く）と見込み。撮像のチームは `REQUEST_GROUP`（まとめた撮像は先頭の依頼のチーム）。配分のないチームの撮像は、配分のある上のチーム（[`TBL_REQUEST_GROUP`](#tbl_request_groupチーム) の `PARENT_GROUP` をたどる）、なければ未配分で数える
- **未配分** = 上限 − 当初の消費枚数 − 配分の合計。チームのない依頼・配分のないチームが使う。チームの残りの合計 ＋ 未配分の残り ＝ 上限の残り
- 撮像計画の計算は、上限の残りに加えて、チーム（の配分か未配分）の残りを超えて採用しない（理由「年間上限（チームの配分の残りなし）」）。手で採用したものは超えても出す（注意つき）
- 配分の合計は「上限 − 当初の消費枚数」まで。移せるのは、移すチーム（か未配分）の残り（見込みを引いたもの）まで

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SENSOR` | センサー | `String(255)` | 上限の `SENSOR`（大文字・小文字・記号は区別しない）。**必須** | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | 上限の `SENSOR_MODE`（空は全モードの上限） | `mode` |
| `QUOTA_ID` | 上限ID | `String(64)` | `SENSOR`・`SENSOR_MODE` の上限の `QUOTA_ID`（[識別符号](#識別符号)。あれば名前より優先） | `quotaId` |
| `YEAR_START` | 年の始まりの日 | `String(16)` | 上限の年の最初の日（`2026-04-01`）。**必須** | `yearStart` |
| `REQUEST_GROUP` | チーム | `String(255)` | チーム名（`TBL_REQUEST_GROUP` の `GROUP_NAME`）。**必須** | `team` |
| `TEAM_ID` | チームID | `String(64)` | `REQUEST_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `teamId` |
| `SHARE_SCENES` | 配分の枚数 | `Integer` | その年のチームの枚数（0 はそのチームは撮れない。行がなければ上のチームの配分か未配分から） | `share` |
| `NOTE` | メモ | `String(1000)` | メモ | `note` |

### `TBL_QUOTA_SHARE_LOG`（配分の記録）

チームの配分を設定した・移した記録（2026-12-19 に追加）。1 回の操作で 1 行、足すだけ。部品「年間撮像上限」の下の「配分の記録」に出す。なくても配分は使える（記録が残らない）。`requestStores[].quotaShareLog`（`requestStores[].quotaShareLogFields`）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LOG_ID` | 記録ID | `String(64)` | 記録の ID（UUID） | `id` |
| `SENSOR` | センサー | `String(255)` | 上限の `SENSOR` | `sensor` |
| `SENSOR_MODE` | センサーモード | `String(255)` | 上限の `SENSOR_MODE` | `mode` |
| `QUOTA_ID` | 上限ID | `String(64)` | `SENSOR`・`SENSOR_MODE` の上限の `QUOTA_ID`（[識別符号](#識別符号)。あれば名前より優先） | `quotaId` |
| `YEAR_START` | 年の始まりの日 | `String(16)` | 上限の年の最初の日（`2026-04-01`） | `yearStart` |
| `ACTION` | 操作 | `String(16)` | `設定`（年の配分をまとめて設定）・`移す`（あるチームの残りを別のチームへ）。**必須** | `action` |
| `FROM_GROUP` | 移したチーム | `String(255)` | 移したチーム（空は未配分から） | `fromTeam` |
| `FROM_TEAM_ID` | 移したチームID | `String(64)` | `FROM_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `fromTeamId` |
| `TO_GROUP` | 移した先のチーム | `String(255)` | 移した先のチーム（空は未配分へ） | `toTeam` |
| `TO_TEAM_ID` | 移した先のチームID | `String(64)` | `TO_GROUP` のチームの `TEAM_ID`（[識別符号](#識別符号)。あれば名前より優先） | `toTeamId` |
| `SCENES` | 枚数 | `Integer` | 移した枚数 | `scenes` |
| `SHARES` | 設定した配分 | `String(4000)` | 設定したあとのチームの配分（`第1班 130・第2班 170・第3班 60`） | `shares` |
| `REASON` | 理由 | `String(1000)` | 理由 | `reason` |
| `ACTOR` | 操作した人 | `String(255)` | 操作した人のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ） | `actor` |
| `ACTED_AT` | 操作日時 | `Date` | 操作した日時 | `at` |

### `TBL_DASHBOARD_COMMENT`（ダッシュボードのコメント）

統合データ分析（ブラウザ）の[ダッシュボード](../features/analysis.md#ダッシュボード)に付けるコメント（2026-12-23 に追加。tsudo の選択「4つとも作る」）。1 コメント 1 行で、返信も 1 行。パネル 1 つか、画面全体に付ける。書くのは MIKAGE だけで（ページは MIKAGE に頼む）、ダッシュボードを開ける人は全員書ける。消せるのは書いた本人とダッシュボードの作成者（ほかの人の返信がある最初のコメントは作成者だけ。返信もいっしょに消える）。ダッシュボードを削除すると、そのコメントも消える。設定ファイルに `dashboardComments`（URL か `{ "url", "fields", "where" }`）を書かなければ、ページに「コメント」のボタンは出ない。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `COMMENT_ID` | コメントID | `String(64)` | `DC-` と 8 文字（ページが決めて送る。送り直しても 2 つにならない）。**必須** | `id` |
| `DASHBOARD_ID` | ダッシュボードID | `String(64)` | [`TBL_DASHBOARD`](#tbl_dashboardダッシュボード) の `DASHBOARD_ID`。**必須** | `dashboard` |
| `PANEL_ID` | パネルID | `String(64)` | 付けたパネル（構成の `panels[].id`）。空は画面全体。**必須** | `panel` |
| `PANEL_TITLE` | パネルの題 | `String(255)` | 書いたときのパネルの題（あとでパネルが消えても、何へのコメントか分かるように） | `panelTitle` |
| `PARENT_ID` | 返信先のコメントID | `String(64)` | 返信なら、最初のコメントの `COMMENT_ID`（返信への返信も最初のコメントに付ける）。**必須** | `parent` |
| `BODY` | 本文 | `String(2000)` | 本文。`<`・`>` は全角で入る（ArcGIS が HTML とみて断らないように）。**必須** | `body` |
| `VIEW_STATE` | 書いたときの表示 | `String(20000)` | 書いたときの期間・共通の条件・選択の JSON（「この表示にする」で戻す。結果の行は入れない） | `state` |
| `AUTHOR_USER` | 書いた人 | `String(255)` | 書いた人のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ）。**必須** | `author` |
| `COMMENTED_AT` | 書いた日時 | `Date` | 書いた日時。**必須** | `at` |
| `RESOLVED_USER` | 対応済みにした人 | `String(255)` | 「対応済みにする」を押した人（最初のコメントだけ） | `doneBy` |
| `RESOLVED_AT` | 対応済みの日時 | `Date` | 押した日時。空は未対応。**必須** | `doneAt` |

### `TBL_DASHBOARD_REVISION`（ダッシュボードの変更履歴）

統合データ分析（ブラウザ）の[ダッシュボード](../features/analysis.md#ダッシュボード)を保存するたびの版（2026-12-23 に追加。tsudo の選択「4つとも作る」）。1 版 1 行で、ダッシュボードごとに新しい 25 版まで（古いものから消す）。書くのは MIKAGE だけ。表を足したあとの最初の保存では、その前の版も 1 行入れる。前の版に戻せるのは作成者だけで、今の版は消さず、前の版の中身を新しい版として保存する。この表に書けなくてもダッシュボードの保存はできる（画面に理由を出す）。ダッシュボードを削除すると、その履歴も消える。設定ファイルに `dashboardRevisions`（URL か `{ "url", "fields", "where" }`）を書かなければ、ページに「履歴」のボタンは出ない。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `DASHBOARD_ID` | ダッシュボードID | `String(64)` | [`TBL_DASHBOARD`](#tbl_dashboardダッシュボード) の `DASHBOARD_ID`。**必須** | `dashboard` |
| `REVISION` | 版 | `Integer` | 版の番号（`TBL_DASHBOARD` の `REVISION`）。**必須** | `revision` |
| `TITLE` | 題名 | `String(255)` | その版の題名 | `title` |
| `DESCRIPTION` | 説明 | `String(1000)` | その版の説明 | `description` |
| `LAYOUT` | 構成 | `String(100000)` | その版の構成の JSON（`TBL_DASHBOARD` の `LAYOUT` と同じ書き方）。**必須** | `layout` |
| `CHANGES` | 変更点 | `String(2000)` | 前の版との違いの文（ページが作る。「パネル「件数」を追加」など） | `changes` |
| `SAVED_USER` | 保存した人 | `String(255)` | 保存した人のユーザー名 | `user` |
| `SAVED_AT` | 保存した日時 | `Date` | 保存した日時 | `at` |
| `APPROVED_BY` | 承認した人 | `String(255)` | 「承認して公開」を押した人のユーザー名（2026-12-23 に追加。`SAVED_USER` は申請した人）。承認を通さない保存と「承認なしで公開」では空。列がなければ、だれが承認したかは残らない | `approved` |

### `TBL_DASHBOARD_METRIC`（ダッシュボードの共通の指標）

統合データ分析（ブラウザ）の[ダッシュボード](../features/analysis.md#ダッシュボード)の「共通の指標」（2026-12-23 に追加。tsudo の選択「2 つとも作る」）。「撮像率」などの式と、その元のデータ（SQL）を、全ダッシュボードで 1 つの定義にする。**保存ごとに 1 行足し、前の行は変えない・消さない**。同じ `METRIC_ID` のうち `REVISION` のいちばん大きい行が今の定義で、残りが変更履歴になる。使わなくなったものは `STATUS` を `廃止` にした行を足す（使っているダッシュボードは動き続け、新しくは選べない）。書くのは MIKAGE だけで、書けるのは担当「管理者」を選んだ人だけ（[担当と使える機能](../features/screen.md#担当と使える機能rolegroups)。ほかの担当と同じく権限ではないので、止めたいときはサーバー側で）。名前と種類はあとから変えられない（ダッシュボードの SQL が `指標(名前)` で呼ぶため）。設定ファイルに `dashboardMetrics`（URL か `{ "url", "fields", "where" }`）を書かなければ、ページに「共通の指標」のボタンは出ない。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `METRIC_ID` | 指標ID | `String(64)` | `DM-` と 8 文字（版が変わっても同じ）。**必須** | `id` |
| `REVISION` | 版 | `Integer` | 1 から。保存のたびに 1 つ上がる。**必須** | `revision` |
| `ITEM_KIND` | 種類 | `String(16)` | `データ`（1 件 1 行の SQL）か `指標`（データの行の集計の式）。**必須** | `kind` |
| `METRIC_NAME` | 名前 | `String(64)` | 名前。種類ごとに 1 つだけ（廃止したものも含めて）。**必須** | `name` |
| `SOURCE_ID` | 元のデータのID | `String(64)` | 指標の元のデータの `METRIC_ID`。データの行では空。**必須** | `source` |
| `DEFINITION` | SQL・式 | `String(100000)` | データの SQL か、指標の式の JSON（`{"text": "…"}`。`<`・`>`・`&` は `\u003c` などで入る。ArcGIS が HTML とみて断らないように）。**必須** | `definition` |
| `KEY_COLUMN` | IDの列 | `String(255)` | データの ID の列（パネルの間の絞り込みで使う） | `key` |
| `TIME_COLUMN` | 期間で使う日時の列 | `String(255)` | データの、ダッシュボードの期間で絞る日時の列 | `time` |
| `UNIT_NAME` | 単位 | `String(64)` | 指標の単位（`%`・`件` など） | `unit` |
| `DECIMAL_PLACES` | 小数の桁 | `Integer` | 指標の小数の桁（0〜6。空は自動） | `digits` |
| `DESCRIPTION` | 説明 | `String(1000)` | 何を数え、何を除くか（パネルの ⓘ に出る） | `note` |
| `STATUS` | 状態 | `String(16)` | `使用中` か `廃止`。**必須** | `status` |
| `REASON` | 変更の理由 | `String(1000)` | この版にした理由（2 版目から必ず入る。パネルの ⓘ に出る） | `reason` |
| `SAVED_USER` | 保存した人 | `String(255)` | 保存した人のユーザー名 | `user` |
| `SAVED_AT` | 保存した日時 | `Date` | 保存した日時 | `at` |

### `TBL_DASHBOARD_EDITING`（ダッシュボードの編集中の人）

統合データ分析（ブラウザ）の[ダッシュボード](../features/analysis.md#ダッシュボード)を今編集している人（2026-12-23 に追加。tsudo の選択「全部作る」）。編集中の画面 1 つに 1 行で、編集を始めると入り、保存・「やめる」・画面を閉じると消える。編集の間は 1 分ごとに `SEEN_AT` を書き直し、3 分たっても書き直されない行（PC のスリープなど）は編集中とみなさない（1 日より古い行は、ほかの人が編集するときに消す）。書くのは MIKAGE だけ。編集を止めるための表ではなく、2 人が同時に編集したときは保存のときに合わせる。設定ファイルに `dashboardEditing`（URL か `{ "url", "fields", "where" }`）を書かなければ、「…も編集中」が出ないだけで、同時の編集を合わせることはできる。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `EDITING_ID` | 編集中の画面のID | `String(64)` | `DE-` と 8 文字（ページが画面ごとに決める）。**必須** | `id` |
| `DASHBOARD_ID` | ダッシュボードID | `String(64)` | [`TBL_DASHBOARD`](#tbl_dashboardダッシュボード) の `DASHBOARD_ID`。**必須** | `dashboard` |
| `EDIT_USER` | 編集中の人 | `String(255)` | 編集している人のユーザー名（[`editTracking`](operations.md#作成者更新者の記録edittracking) と同じ）。**必須** | `user` |
| `STARTED_AT` | 編集を始めた日時 | `Date` | 編集を始めた日時 | `since` |
| `SEEN_AT` | 最後に確かめた日時 | `Date` | 編集中と最後に確かめた日時（1 分ごと）。**必須** | `seen` |

### `TBL_SATELLITE_MODE_LINK`（衛星とモードの紐付け）

どの衛星がどのモードを持つか（形なしのテーブル。衛星 1 つとモード 1 つの組で 1 行。2026-12-25 に追加）。`satelliteModes`（既定は下の名前）。同じモードを何機かで使うとき、モードの性能を `TBL_SENSOR_MODE` の 1 行だけで持てる。使い方は[撮像計画](../features/plan.md#衛星とモードの紐付けsatellitemodes)。

- 行のある衛星は、その行のモードだけを使う。行のない衛星はこれまでどおり、センサー名（`SENSOR`、なければシリーズ、なければ衛星名）が同じモードを全部使う。必要な衛星だけに書けばよく、表がなくても動く
- 衛星とモードは名前ではなく ID（`SAT_ID`・`MODE_ID`）で指すので、名前を変えても、TLE のない衛星でも切れない
- 行の追加・削除は[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml)で。衛星・モードを消すと、その行も消す

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LINK_ID` | 紐付けID | `String(64)` | 行の ID（UUID。編集ツールが付ける）。**必須** | `id` |
| `SAT_ID` | 衛星ID | `String(64)` | 衛星カタログの `SAT_ID`。**必須** | `satellite` |
| `MODE_ID` | モードID | `String(64)` | センサーモードの `MODE_ID`。**必須** | `mode` |
| `IS_DEFAULT` | 既定モード | `SmallInteger` | この衛星のふだんのモードなら 1。衛星のどの行にもなければ、モードの `IS_DEFAULT` | `primary` |

### `TBL_GROUND_STATION`（地上局）

衛星が画像を下ろす地上局（2026-12-25 に追加。tsudo「地上局に関する情報を増強したいから、SDEテーブルに移そうか」）。1 局 1 行のポイント。[衛星・センサー編集ツール](config-file.md#衛星センサー編集ツールtoolssatellite_editorhtml) で直し、プラグインは読むだけ（[入手時間の試算](../features/plan.md#入手時間の試算groundstations)）。前に設定ファイルの `groundStations` に書いていた座標の配列は使えない（この表に入れ直す）。`groundStations.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `STATION_ID` | 地上局ID | `String(64)` | ID（`GS-000001`）。変えない・使い回さない。**必須** | `id` |
| `STATION_NAME` | 地上局名 | `String(255)` | 画面に出す名前（空なら ID） | `name` |
| `OPERATOR_NAME` | 運用者 | `String(255)` | 運用している組織・会社 | `operator` |
| `MIN_ELEVATION` | 最低仰角 | `Double` | 受信できる最も低い仰角（度、0 以上 90 未満）。空は 5 | `minElevation` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_GROUND_STATION_LINK`（地上局の紐付け）

地上局に下ろせる衛星・システム（2026-12-25 に追加）。地上局 × 衛星か、地上局 × システムで 1 行。衛星の行が 1 つでもある衛星は、その行の地上局だけを使う。衛星の行がない衛星は、発注先のシステムの行の地上局を使う。どちらもない衛星は「下ろせる地上局なし」。`groundStations.links.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LINK_ID` | 紐付けID | `String(64)` | ID（UUID） | `id` |
| `STATION_ID` | 地上局ID | `String(64)` | [`TBL_GROUND_STATION`](#tbl_ground_station地上局) の `STATION_ID`。**必須** | `station` |
| `SAT_ID` | 衛星ID | `String(64)` | [`TBL_SATELLITE`](#tbl_satellite衛星カタログ) の `SAT_ID`（衛星の行）。**これか `SYSTEM_NAME` が必須**（両方あれば衛星の行） | `satellite` |
| `SYSTEM_NAME` | システム名 | `String(255)` | システム（設定ファイルの `requestExports` の `system`）。自分の行のない、そのシステムの衛星すべて | `system` |
| `RECEIVE_MIN` | 受信にかかる分 | `Double` | 1 回の受信にかかる分。衛星がこの長さ以上続けて最低仰角より上にいる回だけを使う（空は 0） | `receive` |
| `WAIT_MIN` | 撮像から受信までの分 | `Double` | TLE のない衛星だけに使う: 撮像から受信が始まるまでの標準の分。空なら受信から登録までの時間だけを出す | `wait` |
| `WAIT_LONG_MIN` | 撮像から受信までの長めの分 | `Double` | 同じく、長めの場合の分（空は標準と同じ） | `waitLong` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_PROCESS_STEP`（処理の工程）

受信のあと画像カタログに登録されるまでの処理の工程（画像化処理・システム間転送・検疫など。2026-12-25 に追加。tsudo「画像化処理とか、システム間転送の検疫処理、その辺は統計を取ってフェーズを登録できるといいな」「統計取るのはこっちでやるよ」）。分は人が登録した値をそのまま使い、MIKAGE は集計しない。対象の列（衛星・システム・地上局・種別）は空なら全部。同じ工程名の行が複数当たるときは、対象の列が多く埋まった行を使う（同じ数なら衛星・地上局・システム・種別の順に優先）。標準の分が 0（長めも 0 か空）の行は「その工程を通らない」の意味。`groundStations.steps.fields`（既定は下の名前）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `STEP_ID` | 工程ID | `String(64)` | ID（`STEP-000001`）。変えない・使い回さない | `id` |
| `STEP_NAME` | 工程名 | `String(255)` | 工程の名前（「検疫」）。**必須** | `name` |
| `STEP_ORDER` | 順番 | `Integer` | 小さい順に通る | `order` |
| `SAT_ID` | 衛星ID | `String(64)` | この衛星だけ（空は全衛星） | `satellite` |
| `SYSTEM_NAME` | システム名 | `String(255)` | このシステムの衛星だけ（空は全システム） | `system` |
| `STATION_ID` | 地上局ID | `String(64)` | この地上局で受信したときだけ（空は全局） | `station` |
| `SENSOR_TYPE` | センサー種別 | `String(64)` | この種別の衛星だけ（`光学`・`SAR` など。空は全種別） | `kind` |
| `TYPICAL_MIN` | 標準の分 | `Double` | いつもかかる分（中央値など）。**必須** | `typical` |
| `LONG_MIN` | 長めの分 | `Double` | 長くかかるときの分（90 パーセンタイルなど。空は標準と同じ） | `long` |
| `TIME_FROM` | 稼働の始まり | `String(8)` | 稼働時間の始まり（`08:00`、日本時間）。始まりも終わりも空なら 24 時間 | `from` |
| `TIME_TO` | 稼働の終わり | `String(8)` | 稼働時間の終わり（`20:00`）。始まりより前なら翌日の時刻。稼働時間の中で始めた処理は最後まで続ける | `to` |
| `WEEKDAYS_ONLY` | 平日だけ | `SmallInteger` | 1 で土曜・日曜は始めない（祝日は平日とみなす） | `weekdays` |
| `SOURCE` | 統計の出典 | `String(255)` | 分の元にした統計の期間と件数（メモとして出すだけ） | `source` |
| `NOTE` | メモ | `String(2000)` | メモ | `note` |

### `TBL_TICKET_PROJECT`（チケットのプロジェクト）

[チケット管理](../features/tickets.md)のプロジェクト（形なしのテーブル。1 プロジェクト 1 行。2026-12-27 に追加。tsudo「プロジェクト単位にした上で、プロジェクトごとにチケット作れるチームを決める(もしくは全員)」「プロジェクトは誰でも作れるように」）。書くのは MIKAGE だけ。チームは名前でなく `TBL_REQUEST_GROUP` の `TEAM_ID` で持つ。見られる人を絞っても画面で隠すだけで、サービスに直接つなぐと読める。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `PROJECT_ID` | プロジェクトID | `String(64)` | `TP-` と 8 文字。MIKAGE が付ける。設定ファイルの `tickets.feedbackProject` に書くのはこの値。**必須** | `id` |
| `PROJECT_NAME` | プロジェクト名 | `String(255)` | プロジェクトの名前。**必須** | `name` |
| `DESCRIPTION` | 説明 | `String(2000)` | 何のプロジェクトか | `description` |
| `COLOR_CODE` | 色 | `String(16)` | 一覧に出す色（`#2257c9`） | `color` |
| `TEMPLATE_KIND` | 作ったときのテンプレート | `String(16)` | 作ったときのテンプレート（`DEV` 開発管理・`WORK` 業務管理・`AI` AI 管理・`EMPTY` 空） | `template` |
| `CREATE_ALL` | 全員が作れる | `SmallInteger` | 1: 全員がチケットを作れる。0: `CREATE_TEAM_IDS` のチームだけ | `createAll` |
| `CREATE_TEAM_IDS` | 作れるチームのID | `String(4000)` | チケットを作れるチームの `TEAM_ID` のカンマ区切り。下のチームの人も作れる | `createTeams` |
| `WORK_ALL` | 全員が進められる | `SmallInteger` | 1: 全員が状態・担当などを変えられる。0: `WORK_TEAM_IDS` のチームと、管理者・担当の本人 | `workAll` |
| `WORK_TEAM_IDS` | 進めるチームのID | `String(4000)` | 進めるチームの `TEAM_ID` のカンマ区切り | `workTeams` |
| `VIEW_MODE` | 見られる人 | `String(16)` | `ALL` 全員が見られる・`MEMBERS` 進める人と、作った本人・担当・ウォッチしている人だけ | `viewMode` |
| `MANAGER_USERS` | 管理者 | `String(4000)` | プロジェクトの設定を変えられる人のユーザー名のカンマ区切り。作った人が最初に入る | `managers` |
| `OWNER_USER` | 作成者 | `String(255)` | プロジェクトを作った人のユーザー名 | `owner` |
| `SECURITY_LEVEL_MAX` | 機密区分の上限 | `String(64)` | このプロジェクトのチケットに付けられるいちばん高い機密区分（`classification` の `levels` の符号。符号のない区分は名前）。これを超えるチケットの登録・変更・移動と、添付は断る。空なら上限なし。無くても動く | `maxLevel` |
| `ARCHIVED` | 終了 | `SmallInteger` | 1: 終了（一覧から隠し、チケットを足せない） | `archived` |
| `SORT_ORDER` | 順番 | `Integer` | 一覧の順番 | `order` |
| `REVISION` | 版 | `Integer` | 保存のたびに 1 増える。同時の編集を見つけるのに使う | `revision` |

### `TBL_TICKET_OPTION`（チケットの状態・種類・部品）

プロジェクトごとに決める状態・種類・部品（形なしのテーブル。1 つ 1 行。2026-12-27 に追加。tsudo「状態のリストもプロジェクトごとに決められるようにして」）。`OPTION_TYPE` で見分ける。状態は必ず区分（未着手・進行中・完了）に入り、プロジェクトをまたぐ集計は区分で数える。チケットで使った選択肢は行を消さず `ACTIVE` を 0 にする。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `OPTION_ID` | 選択肢ID | `String(64)` | `TO-` と 8 文字。**必須** | `id` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | `TBL_TICKET_PROJECT` の `PROJECT_ID`。**必須** | `project` |
| `OPTION_TYPE` | 何の選択肢か | `String(16)` | `STATE` 状態・`KIND` 種類・`PART` 部品。**必須** | `type` |
| `OPTION_NAME` | 名前 | `String(255)` | 画面に出す名前。**必須** | `name` |
| `COLOR_CODE` | 色 | `String(16)` | 札の色（`gray`・`blue`・`orange`・`purple`・`green`・`red`・`teal`・`pink`） | `color` |
| `SORT_ORDER` | 順番 | `Integer` | 並び順（かんばんの列の順） | `order` |
| `STATE_CLASS` | 状態の区分 | `String(16)` | 状態の区分: `TODO` 未着手・`DOING` 進行中・`DONE` 完了（状態だけ） | `stateClass` |
| `ITEM_LIMIT` | 件数の上限 | `Integer` | かんばんの列に入れる件数の上限（状態だけ。空なら上限なし） | `limit` |
| `PAUSES_CLOCK` | 目標の時間を止める | `SmallInteger` | 1: この状態の間、目標の時間を止める（状態だけ） | `pauses` |
| `ACTIVE` | 使用中 | `SmallInteger` | 0: 使わなくなった選択肢（前のチケットの名前を出すために残す） | `active` |

### `TBL_TICKET`（チケット）

チケット（形なしのテーブル。1 件 1 行。2026-12-27 に追加）。人に見せる番号は `TICKET_NO`（`TKT-000001`。`assign_ids.py` のシーケンスと属性ルールが振る。なければ MIKAGE が次の番号を振る）で、表どうしは `TICKET_ID` で結ぶ。添付ファイルは、この表の ArcGIS の添付に置く（使えないサービスでは添付の欄が出ない）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `TICKET_ID` | チケットID | `String(64)` | `TK-` と 8 文字。MIKAGE が付け、変えない。**必須** | `id` |
| `TICKET_NO` | 番号 | `String(64)` | 人に見せる番号 `TKT-000001`。全プロジェクトの通しで、別のプロジェクトへ移しても変わらない。**必須** | `no` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | `TBL_TICKET_PROJECT` の `PROJECT_ID`。**必須** | `project` |
| `TITLE` | 題名 | `String(255)` | 題名。**必須** | `title` |
| `BODY` | 内容 | `String(20000)` | 内容（文字だけ） | `body` |
| `KIND_ID` | 種類のID | `String(64)` | 種類（`TBL_TICKET_OPTION` の `OPTION_ID`） | `kind` |
| `STATE_ID` | 状態のID | `String(64)` | 状態（`TBL_TICKET_OPTION` の `OPTION_ID`）。**必須** | `state` |
| `STATE_CLASS` | 状態の区分 | `String(16)` | 今の状態の区分（`TODO`・`DOING`・`DONE`）。プロジェクトをまたぐ集計に使う。**必須** | `stateClass` |
| `PRIORITY` | 優先度 | `String(16)` | `URGENT` 緊急・`HIGH` 高・`MIDDLE` 中・`LOW` 低 | `priority` |
| `IMPACT` | 影響 | `String(16)` | `STOP` 仕事が止まる・`HARD` 不便・`MINOR` 気になる程度 | `impact` |
| `ASSIGNEE_USER` | 担当 | `String(255)` | 担当のユーザー名 | `assignee` |
| `REPORTER_USER` | 報告者 | `String(255)` | 報告者のユーザー名 | `reporter` |
| `REPORTED_AT` | 報告日時 | `Date` | 報告した日時 | `reportedAt` |
| `PART_ID` | 部品のID | `String(64)` | 部品（`TBL_TICKET_OPTION` の `OPTION_ID`） | `part` |
| `LABELS` | ラベル | `String(1000)` | ラベルのカンマ区切り | `labels` |
| `START_AT` | 開始 | `Date` | 始める日（ロードマップ） | `start` |
| `DUE_AT` | 期限 | `Date` | 期限 | `due` |
| `FOUND_VERSION` | 発生バージョン | `String(64)` | 起きた MIKAGE のバージョン | `foundVersion` |
| `FIXED_VERSION` | 修正バージョン | `String(64)` | 直したものが入ったバージョン | `fixedVersion` |
| `PARENT_TICKET_ID` | 親のチケットID | `String(64)` | 親のチケットの `TICKET_ID` | `parent` |
| `SPRINT_ID` | スプリントのID | `String(64)` | スプリント（`TBL_TICKET_PLAN` の `PLAN_ID`） | `sprint` |
| `RELEASE_ID` | リリースのID | `String(64)` | リリース（`TBL_TICKET_PLAN` の `PLAN_ID`） | `release` |
| `ESTIMATE_HOURS` | 見積もりの時間 | `Double` | 見積もり（時間） | `estimate` |
| `SPENT_HOURS` | 作業した時間 | `Double` | 作業時間の合計（`TBL_TICKET_WORK` から） | `spent` |
| `RANK_ORDER` | 並び順 | `Double` | かんばん・計画での並び順（小さいほど上） | `rank` |
| `RESPONSE_DUE_AT` | 初動の目標 | `Date` | 初動の目標の日時 | `responseDue` |
| `RESPONDED_AT` | 初動の日時 | `Date` | 報告者のほかの人が最初に動いた日時 | `respondedAt` |
| `RESOLVE_DUE_AT` | 解決の目標 | `Date` | 解決の目標の日時（止めていた時間の分だけ延びる） | `resolveDue` |
| `CLOSED_AT` | 完了した日時 | `Date` | 完了の区分に入った日時。開き直すと空 | `closedAt` |
| `PAUSED_AT` | 時計を止めた日時 | `Date` | 目標の時間を止めた日時（止めている間だけ） | `pausedAt` |
| `PAUSED_MIN` | 時計を止めていた分 | `Double` | 止めていた営業時間の合計（分） | `pausedMinutes` |
| `APPROVAL_STATE` | 承認の状態 | `String(16)` | 空: 要らない・`NEEDED` 申請前・`WAITING` 承認待ち・`APPROVED` 承認済み・`RETURNED` 差し戻し | `approval` |
| `ERROR_CODE` | エラーコード | `String(16)` | エラーから報告したときのコード（`E305`） | `errorCode` |
| `ERROR_KEY` | 同じエラーの印 | `String(64)` | 同じエラーかを見分ける印（コードと、数や名前を除いたエラーの文から作る） | `errorKey` |
| `SAME_COUNT` | 同じエラーの件数 | `Integer` | 同じエラーの件数（「自分も同じ」の分も） | `sameCount` |
| `CONTEXT_INFO` | 自動で付いた情報 | `String(100000)` | 自動で付いた情報の JSON（バージョン・画像・監査ログの直前の行） | `context` |
| `CUSTOM_VALUES` | 独自の項目 | `String(20000)` | プロジェクトの独自の項目の JSON（項目の ID → 値） | `custom` |
| `ACTIVITY_AT` | 最後の動き | `Date` | 最後に変えた・コメントした日時 | `activityAt` |
| `REVISION` | 版 | `Integer` | 保存のたびに 1 増える。同時の編集を見つけるのに使う | `revision` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | チケットの機密区分（`classification` の `levels` の[符号](operations.md#区分の符号と日本語英語の名前)。符号のない区分は名前。[1 件ごとの機密区分](operations.md#1-件ごとの機密区分)）。登録する人・進める人が選ぶ。空ならこの表の区分。無くても動く | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | チケットの情報の種類（`categories` の符号。符号のない種類は名前。`,` 区切り）。無くても動く | `securityCategory` |

### `TBL_TICKET_COMMENT`（チケットのコメント）

チケットのコメント（形なしのテーブル。1 件 1 行。2026-12-27 に追加）。直す・消すのは書いた本人。プロジェクトの管理者は消せる。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `COMMENT_ID` | コメントID | `String(64)` | `TC-` と 8 文字。**必須** | `id` |
| `TICKET_ID` | チケットID | `String(64)` | `TBL_TICKET` の `TICKET_ID`。**必須** | `ticket` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | チケットの `PROJECT_ID` | `project` |
| `BODY` | 本文 | `String(10000)` | 本文（文字だけ）。**必須** | `body` |
| `AUTHOR_USER` | 書いた人 | `String(255)` | 書いた人のユーザー名。**必須** | `author` |
| `COMMENTED_AT` | 書いた日時 | `Date` | 書いた日時。**必須** | `at` |
| `EDITED_AT` | 直した日時 | `Date` | 直した日時 | `editedAt` |
| `MENTIONS` | 指名した人 | `String(4000)` | @ で指名した人のユーザー名のカンマ区切り | `mentions` |
| `ATTACHMENT_IDS` | 添付のID | `String(1000)` | いっしょに付けた添付の番号（`TBL_TICKET` の添付の ID）のカンマ区切り | `files` |

### `TBL_TICKET_CHANGE`（チケットの変更の記録）

チケットの変更の記録（形なしのテーブル。1 操作 1 行で、行は足すだけ。2026-12-27 に追加）。だれが、いつ、何を、どの値からどの値へ変えたかと、承認の操作を残す。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CHANGE_ID` | 記録ID | `String(64)` | `TH-` と 8 文字。**必須** | `id` |
| `TICKET_ID` | チケットID | `String(64)` | `TBL_TICKET` の `TICKET_ID`。**必須** | `ticket` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | チケットの `PROJECT_ID` | `project` |
| `ACTION` | 操作 | `String(16)` | `CREATE` 作成・`UPDATE` 変更・`LINK` つながり・`ATTACH` 添付・`REQUEST` 承認の申請・`APPROVE` 承認・`RETURN` 差し戻し・`SAME` 自分も同じ・`AUTO` 自動化。**必須** | `action` |
| `ACTOR_USER` | 操作した人 | `String(255)` | 操作した人のユーザー名。**必須** | `actor` |
| `ACTED_AT` | 操作日時 | `Date` | 操作の日時。**必須** | `at` |
| `FROM_STATE_ID` | 前の状態のID | `String(64)` | 状態を変えたとき、前の状態の `OPTION_ID` | `fromState` |
| `TO_STATE_ID` | 後の状態のID | `String(64)` | 状態を変えたとき、後の状態の `OPTION_ID` | `toState` |
| `CHANGES` | 変更した項目 | `String(20000)` | 変えた項目の JSON（`[{"field", "from", "to", "fromText", "toText"}]`） | `changes` |
| `NOTE` | メモ | `String(1000)` | 理由・メモ | `note` |

### `TBL_TICKET_LINK`（チケットのつながり）

チケットどうしのつながり（先に終わらせる・重複・関連）と、MIKAGE のデータ（画像・観測記録・撮像依頼・ダッシュボードなど）へのリンク（形なしのテーブル。1 つ 1 行。2026-12-27 に追加）。親子は `TBL_TICKET` の `PARENT_TICKET_ID`。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LINK_ID` | つながりID | `String(64)` | `TL-` と 8 文字。**必須** | `id` |
| `TICKET_ID` | チケットID | `String(64)` | つなぐ元の `TICKET_ID`。**必須** | `ticket` |
| `LINK_TYPE` | つながりの種類 | `String(16)` | `BLOCKS` 相手より先に終わらせる・`DUPLICATE` 相手と重複・`RELATED` 関連・`ITEM` MIKAGE のデータ。**必須** | `type` |
| `TO_TICKET_ID` | 相手のチケットID | `String(64)` | 相手の `TICKET_ID`（チケットどうしのとき） | `to` |
| `ITEM_KIND` | データの種類 | `String(16)` | `IMAGE` 画像・`OBSERVATION` 観測記録・`REQUEST` 撮像依頼・`EVENT` イベント・`BUILDING` 建物（大文字。種類が `ITEM` のとき） | `itemKind` |
| `ITEM_ID` | データのID | `String(255)` | データの ID | `itemId` |
| `ITEM_NAME` | データの名前 | `String(1000)` | 画面に出す名前 | `itemName` |
| `LINKED_USER` | つないだ人 | `String(255)` | つないだ人のユーザー名 | `user` |
| `LINKED_AT` | つないだ日時 | `Date` | つないだ日時 | `at` |

### `TBL_TICKET_WATCH`（チケットのウォッチ）

チケットをウォッチする人・「自分も同じ」を押した人と、どこまで読んだか（形なしのテーブル。1 人 1 チケット 1 行。2026-12-27 に追加）。`TICKET_ID` が `*` の行は、その人が通知をどこまで読んだか。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `WATCH_ID` | ウォッチID | `String(64)` | `TW-` と 8 文字。**必須** | `id` |
| `TICKET_ID` | チケットID | `String(64)` | `TBL_TICKET` の `TICKET_ID`。`*` はその人の通知全体。**必須** | `ticket` |
| `USER_NAME` | 利用者名 | `String(255)` | 利用者のユーザー名。**必須** | `user` |
| `WATCHING` | ウォッチ中 | `SmallInteger` | 1: ウォッチ中（変化が通知に出る） | `watching` |
| `SAME_ERROR` | 自分も同じ | `SmallInteger` | 1: 「自分も同じ」を押した | `same` |
| `READ_AT` | 読んだ日時 | `Date` | 最後に開いた日時 | `readAt` |

### `TBL_TICKET_WORK`（チケットの作業時間）

チケットに使った時間（形なしのテーブル。1 回 1 行。2026-12-27 に追加）。合計は `TBL_TICKET` の `SPENT_HOURS` にも書く。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `WORK_ID` | 作業ID | `String(64)` | `TT-` と 8 文字。**必須** | `id` |
| `TICKET_ID` | チケットID | `String(64)` | `TBL_TICKET` の `TICKET_ID`。**必須** | `ticket` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | チケットの `PROJECT_ID` | `project` |
| `USER_NAME` | 作業した人 | `String(255)` | 作業した人のユーザー名。**必須** | `user` |
| `WORKED_AT` | 作業した日 | `Date` | 作業した日 | `at` |
| `WORK_HOURS` | 時間 | `Double` | 時間（1.5 = 1 時間半）。**必須** | `hours` |
| `NOTE` | メモ | `String(1000)` | 何をしたか | `note` |

### `TBL_TICKET_PLAN`（スプリント・リリース）

チケットを入れる計画（形なしのテーブル。1 つ 1 行。2026-12-27 に追加）: 期間を区切って進めるスプリントと、まとめて出すリリース。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `PLAN_ID` | 計画ID | `String(64)` | `TN-` と 8 文字。**必須** | `id` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | `TBL_TICKET_PROJECT` の `PROJECT_ID`。**必須** | `project` |
| `PLAN_TYPE` | 計画の種類 | `String(16)` | `SPRINT` スプリント・`RELEASE` リリース。**必須** | `type` |
| `PLAN_NAME` | 名前 | `String(255)` | 名前。**必須** | `name` |
| `GOAL` | 目標 | `String(2000)` | 何を終わらせるか | `goal` |
| `START_AT` | 開始 | `Date` | 始める日 | `start` |
| `END_AT` | 終了 | `Date` | 終える日・出す日 | `end` |
| `STATUS` | 状態 | `String(16)` | `PLANNED` 予定・`ACTIVE` 進行中・`DONE` 終了 | `status` |
| `RELEASE_NOTE` | リリースノート | `String(20000)` | リリースノート（リリースだけ） | `notes` |
| `SORT_ORDER` | 順番 | `Integer` | 順番 | `order` |

### `TBL_TICKET_SETTING`（チケットの設定）

プロジェクトごとの細かい設定と、保存した検索（形なしのテーブル。1 つ 1 行。2026-12-27 に追加）。`SETTING_TYPE` で見分け、中身は `DEFINITION` の JSON（形は[チケット管理](../features/tickets.md#設定の中身)）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `SETTING_ID` | 設定ID | `String(64)` | `TS-` と 8 文字。**必須** | `id` |
| `PROJECT_ID` | プロジェクトID | `String(64)` | `TBL_TICKET_PROJECT` の `PROJECT_ID`。空は全プロジェクト（保存した検索） | `project` |
| `SETTING_TYPE` | 設定の種類 | `String(16)` | `SLA` 目標の時間・`FLOW` 進める順番・`FIELD` 独自の項目と必須・`APPROVAL` 承認・`RULE` 自動化・`TEMPLATE` チケットのテンプレート・`REPEAT` 繰り返し・`SEARCH` 保存した検索。**必須** | `type` |
| `SETTING_NAME` | 名前 | `String(255)` | 名前 | `name` |
| `OWNER_USER` | 作成者 | `String(255)` | 作った人のユーザー名 | `owner` |
| `SHARED` | 全員で使う | `SmallInteger` | 1: 全員で使う（保存した検索） | `shared` |
| `ACTIVE` | 使用中 | `SmallInteger` | 0: 止めている | `active` |
| `DEFINITION` | 中身 | `String(100000)` | 中身の JSON。**必須** | `body` |
| `LAST_RUN_AT` | 最後に動いた日時 | `Date` | 繰り返し・自動化が最後に動いた日時 | `ranAt` |
| `SORT_ORDER` | 順番 | `Integer` | 順番 | `order` |
| `REVISION` | 版 | `Integer` | 保存のたびに 1 増える | `revision` |

### `TBL_NOTICE`（通知）

出来事を、知らせる相手ごとに 1 行ずつ置く汎用の通知（形なしのテーブル。2026-12-28 に追加。tsudo「チケット切られたら通知とかほしい」「SDEに汎用通知テーブル用意する？」）。今はチケットの起票と、自動化の「通知」（[汎用通知](../features/tickets.md#汎用通知notices)）。書くのは起票などをした人の MIKAGE で、読むのは宛先の人の MIKAGE。`notices`（URL か `{ "url", "fields", "where", "mail" }`、既定は下の名前）。設定や表がないときは、これまでの通知だけが届く。

チームとグループは人に分けず 1 行で書き、だれが入っているかは読む側が見る（起票した人は「開発者グループ」の名簿を読めないため）。同じ出来事の行は `EVENT_KEY` が同じで、2 つの宛先に当てはまる人にも 1 回だけ出る。30 日より古い行は[チケットの定期処理](../features/tickets.md#定期処理タスクスケジューラ)が消す。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `NOTICE_ID` | 通知ID | `String(64)` | `NT-` と 8 文字。**必須** | `id` |
| `EVENT_KEY` | 出来事のキー | `String(255)` | 出来事 1 つに 1 つ（例 `TICKET:TK-7Q3KD9XM:CREATE`）。**必須** | `event` |
| `NOTICE_KIND` | 通知の種類 | `String(32)` | `TICKET_CREATE` 新しいチケット・`TICKET_RULE` 自動化の「通知」と、[メール](../features/tickets.md#通知のメールnoticesmail)のために定期処理が書く種類（`TICKET_ASSIGN`・`REQUEST_APPROVAL` など。画面には出さない）。**必須** | `kind` |
| `TARGET_KIND` | 宛先の種類 | `String(16)` | `USER` 人・`TEAM` チーム・`GROUP` ポータルのグループ。**必須** | `targetKind` |
| `TARGET_ID` | 宛先 | `String(255)` | ユーザー名（大文字・小文字は区別しない）・チームの `TEAM_ID`・グループの ID。**必須** | `target` |
| `TITLE` | 題名 | `String(500)` | 題名（チケットは番号と題名） | `title` |
| `BODY` | 内容 | `String(2000)` | 内容（自動化は、その名前） | `body` |
| `ITEM_KIND` | データの種類 | `String(32)` | 開くもの。`TICKET` チケット・`REQUEST` 撮像依頼 | `itemKind` |
| `ITEM_ID` | データのID | `String(255)` | 開くものの ID（チケットは `TICKET_ID`、撮像依頼は `REQ_ID`） | `item` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | 題名と内容の[機密区分](operations.md#機密区分の表示classification)（チケットの区分） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 情報の種類（カンマ区切り） | `securityCategory` |
| `ACTOR_USER` | した人 | `String(255)` | した人のユーザー名（本人には出さない）。定期処理が動かした自動化は空 | `by` |
| `NOTICED_AT` | 知らせた日時 | `Date` | 知らせた日時。**必須** | `at` |
| `MAILED_AT` | メールを送った日時 | `Date` | [メール](../features/tickets.md#通知のメールnoticesmail)を送った日時（宛先のアドレスがない行は、確かめた日時。まだなら空） | `mailedAt` |

### `TBL_KNOWLEDGE`（ナレッジの記事）

[ナレッジ](../features/knowledge.md)の記事（形なしのテーブル。1 記事 1 行。2026-12-30 に追加。tsudo「AIモデルの管理以外スレッドわけて設計してみて」、設計方針の承認は同じ日）。今公開している中身だけを置く。下書きと承認待ちは [`TBL_KNOWLEDGE_REVISION`](#tbl_knowledge_revisionナレッジの版) にあり、はじめて公開したときに行ができる。設定は `knowledge`（`{ "url", "links", "figures", "revisions" }`、4 つそろうと使える）。

本文の `<` と `>` は全角で入る（ArcGIS の HTML の検査に触れないため）。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `KNOWLEDGE_ID` | 記事ID | `String(64)` | `KN-` と 8 文字。MIKAGE が付ける。記事を引用するときもこの値。**必須** | `id` |
| `KNOWLEDGE_KIND` | 種類 | `String(16)` | `IDENTIFY` 見分け方・`METHOD` 判読の要領・`CLASS_RULE` 分類のルール・`WORK_RULE` 運用のルール。ルールの 2 つは管理人が承認してから公開。**必須** | `kind` |
| `TITLE` | 題名 | `String(255)` | 題名。**必須** | `title` |
| `SUMMARY` | ひと目で | `String(500)` | 一覧とフォームに出す要点。**必須**（列が必要。値は空でもよい） | `summary` |
| `BODY` | 本文 | `String(100000)` | 本文（Markdown の一部。[本文の書き方](../features/knowledge.md#本文の書き方)）。**必須** | `body` |
| `MANAGER_USER` | 管理人 | `String(255)` | 記事の管理人のユーザー名。担当「管理者」の人は、いつでも全部の記事の管理人 | `manager` |
| `FIRST_AUTHOR_USER` | 最初に書いた人 | `String(255)` | 最初に書いた人のユーザー名（見分け方・要領を「しまう」ことができる） | `firstBy` |
| `FIRST_WRITTEN_AT` | 最初に公開した日時 | `Date` | 最初に公開した日時 | `firstAt` |
| `AUTHOR_USER` | 今の版を書いた人 | `String(255)` | 今の版を書いた人のユーザー名（承認した人ではない）。**必須** | `by` |
| `WRITTEN_AT` | 今の版の日時 | `Date` | 今の版を公開した日時。**必須** | `at` |
| `REVIEW_MONTHS` | 見直しの間隔（月） | `Integer` | 見直しの間隔（月）。0 か空は見直しなし | `reviewMonths` |
| `REVIEW_AT` | 見直しの時期 | `Date` | 見直しの時期。保存か「確かめた」から `REVIEW_MONTHS` か月あと | `reviewAt` |
| `CHECKED_USER` | 確かめた人 | `String(255)` | 「確かめた」を最後に押した人のユーザー名 | `checkedBy` |
| `CHECKED_AT` | 確かめた日時 | `Date` | その日時 | `checkedAt` |
| `ARCHIVED` | しまった | `SmallInteger` | 1 = しまった（一覧とフォームに出さない。戻せる） | `archived` |
| `REVISION` | 版 | `Integer` | 公開のたびに 1 増える（同時の編集の確かめに使う）。**必須** | `revision` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | [機密区分](operations.md#機密区分の表示classification)。載せた写真の区分より下にならない | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 情報の種類（カンマ区切り） | `securityCategory` |

### `TBL_KNOWLEDGE_LINK`（ナレッジの記事と分類）

記事が、どの分類・個体についてのものか（形なしのテーブル。1 つ 1 行。2026-12-30 に追加）。名前ではなく ID でつなぐので、分類の名前や場所を直しても切れない。`knowledge.links`。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `LINK_ID` | つながりID | `String(64)` | `KL-` と 8 文字。**必須** | `id` |
| `KNOWLEDGE_ID` | 記事ID | `String(64)` | 記事の ID。**必須** | `article` |
| `TARGET_KIND` | つなぐもの | `String(16)` | `CLASS` 分類・`MEMBER` 個体。**必須** | `targetKind` |
| `TARGET_ID` | 分類・個体のID | `String(64)` | 分類の `CLASS_ID`・個体の `MEMBER_ID`。**必須** | `target` |
| `TARGET_NAME` | 書いた時の名前 | `String(500)` | 保存したときの名前（分類が消えたあとに出す。ふだんは今の名前を出す） | `name` |
| `SORT_ORDER` | 順番 | `Integer` | 記事の中の順番 | `order` |

### `TBL_KNOWLEDGE_FIGURE`（ナレッジの写真）

記事に載せた写真（形なしのテーブル。1 枚 1 行、写真はその行の添付。2026-12-30 に追加）。説明の文は本文にある。前の版が使うので、本文から外しても行は消さない。`knowledge.figures`。添付を有効にするのは `create_tables.py`。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `FIGURE_ID` | 写真ID | `String(64)` | `KF-` と 8 文字。本文には `figure:KF-…` で入る。**必須** | `id` |
| `KNOWLEDGE_ID` | 記事ID | `String(64)` | 記事の ID。**必須** | `article` |
| `FILE_NAME` | ファイル名 | `String(255)` | 写真のファイル名 | `file` |
| `OBS_ID` | 元の観測記録のID | `String(64)` | 観測記録から足したときの、記録の ID | `obs` |
| `IMAGE_ID` | 元の画像のID | `String(255)` | その画像の ID（画像カタログの `IMAGE_ID`） | `image` |
| `IMAGE_TIME` | 撮像日時 | `Date` | その撮像日時 | `imageTime` |
| `SATELLITE` | 衛星 | `String(255)` | その衛星名 | `satellite` |
| `SENSOR_TYPE` | センサー種別 | `String(64)` | その衛星の種別（光学・SAR など） | `sensorType` |
| `PLACE_NAME` | 場所 | `String(255)` | 記録のある地域の名前（いちばん狭いもの） | `place` |
| `KIND` | 種別 | `String(500)` | 記録の種別 | `kind` |
| `ADDED_USER` | 足した人 | `String(255)` | 足した人のユーザー名。**必須** | `by` |
| `ADDED_AT` | 足した日時 | `Date` | 足した日時。**必須** | `at` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | [機密区分](operations.md#機密区分の表示classification)（記録と画像の高いほう） | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 情報の種類（カンマ区切り） | `securityCategory` |

### `TBL_KNOWLEDGE_REVISION`（ナレッジの版）

記事の版（形なしのテーブル。2026-12-30 に追加）。公開した版は 1 版 1 行で残り、前の版との違いを見て戻せる。書きかけも、1 人 1 記事に 1 行でここに置く（本人だけに見える）。`knowledge.revisions`。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `REVISION_ID` | 版ID | `String(64)` | `KR-` と 8 文字。**必須** | `id` |
| `KNOWLEDGE_ID` | 記事ID | `String(64)` | 記事の ID（はじめて公開する前から決まっている）。**必須** | `article` |
| `STATE` | 状態 | `String(16)` | `DRAFT` 下書き・`WAITING` 承認待ち・`RETURNED` 差し戻し・`PUBLISHED` 公開した版。**必須** | `state` |
| `REVISION` | 版 | `Integer` | 公開した版の番号（公開前は 0）。**必須** | `revision` |
| `BASE_REVISION` | 書き始めたときの版 | `Integer` | 書き始めたときに公開されていた版。違っていれば、ほかの人の保存を知らせる。**必須** | `base` |
| `KNOWLEDGE_KIND` | 種類 | `String(16)` | `IDENTIFY` 見分け方・`METHOD` 判読の要領・`CLASS_RULE` 分類のルール・`WORK_RULE` 運用のルール。**必須** | `kind` |
| `TITLE` | 題名 | `String(255)` | 題名。**必須** | `title` |
| `SUMMARY` | ひと目で | `String(500)` | 要点。**必須** | `summary` |
| `BODY` | 本文 | `String(100000)` | その版の本文。**必須** | `body` |
| `LINKS` | つなぐ分類・個体 | `String(20000)` | つなぐ分類・個体の JSON（`[{ "kind", "id", "name" }]`）。**必須** | `links` |
| `REVIEW_MONTHS` | 見直しの間隔（月） | `Integer` | 見直しの間隔（月） | `reviewMonths` |
| `NOTE` | 変更のひとこと | `String(500)` | 変更のひとこと | `note` |
| `AUTHOR_USER` | 書いた人 | `String(255)` | 書いた人のユーザー名。**必須** | `by` |
| `WRITTEN_AT` | 書いた日時 | `Date` | 書いた日時（公開した版は公開の日時）。**必須** | `at` |
| `DECIDED_USER` | 承認・差し戻しをした人 | `String(255)` | 承認か差し戻しをした管理人のユーザー名（承認の要らない版は空） | `decidedBy` |
| `DECIDED_AT` | 承認・差し戻しの日時 | `Date` | その日時 | `decidedAt` |
| `DECIDED_NOTE` | 差し戻しの理由 | `String(1000)` | 差し戻しの理由 | `decidedNote` |
| `SECURITY_LEVEL` | 機密区分 | `String(64)` | [機密区分](operations.md#機密区分の表示classification) | `securityLevel` |
| `SECURITY_CATEGORY` | 情報の種類 | `String(255)` | 情報の種類（カンマ区切り） | `securityCategory` |

### `TBL_DATA_CHANGE`（データの変更の記録）

設定ファイルの `dataChanges.url`。[データ管理](../features/data-management.md)で分類を統合したとき・記録を付け直したときと、QGIS の「分類体系の編集」で分類の名前を変えた・移したときに、1 つの変更で 1 行。だれが・いつ・なぜ・何を何にしたかと、どこまで進んだかを残す。前の名前で届いたデータを今の分類として読むのにも使うので、**行を消さない**（消すと、その変更の前の名前は読めなくなる）。「新しく増えた項目」を始めたときと、項目を「このまま」にしたときも、ここに 1 行ずつ残す（データは変えない）。書くのは MIKAGE だけ。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `CHANGE_ID` | 変更ID | `String(64)` | 変更の ID（`DC-XXXXXXXX`）。**必須** | `id` |
| `CHANGE_KIND` | したこと | `String(32)` | `CLASS_MERGE` 分類の統合・`MEMBER_MERGE` 個体の統合・`ACTIVITY_MERGE` 活動の統合・`CLASS_RENAME` 分類の名前の変更か移動・`DATA_FIX` データの点検で直した・`DATA_NUMBER` データの点検で識別符号を振った・`CLASS_RELABEL` 記録の付け直しで分類を変えた・`ACTIVITY_RELABEL` 記録の付け直しで活動を変えた・`REVIEW_START` 「新しく増えた項目」を始めた・`REVIEW_KEEP` 新しい項目を「このまま」にした（未確認に戻すと `STATE` が `UNDONE`）。**必須** | `kind` |
| `STATE` | 状態 | `String(16)` | `RUNNING` 書き換えの途中・`DONE` 完了・`UNDOING` 元に戻す途中・`UNDONE` 元に戻した。**必須** | `state` |
| `BEFORE_NAMES` | 変える前の名前 | `String(2000)` | 変える前の分類（`船舶 > 貨物`。統合で複数なら改行で区切る）。個体の統合では個体（`第二丸（船舶 > 貨物船）`）、活動の統合では活動。**必須** | `before` |
| `AFTER_NAME` | 変えたあとの名前 | `String(1000)` | 変えたあとの分類（統合では残した分類・個体・活動）。**必須** | `after` |
| `NAME_PAIRS` | 前の名前と今の名前 | `String(100000)` | 前の名前と今の名前の組の JSON（`[{ "from", "to", "fromId", "toId" }]`。ID は、ちがう分類になったときだけ。活動は `[{ "word", "to", "root" }]`、`root` は大分類。個体は `[{ "member", "to", "names", "kind" }]`、対象物は `[{ "thing", "to" }]`、どちらも ID）。前の名前の読み替えに使う。**必須** | `names` |
| `DETAIL` | 中身 | `String(100000)` | 統合の指定・表ごとの件数・元に戻さなかったものの JSON。`REVIEW_KEEP` は確認した項目（`{ "type", "id" }`）。**必須** | `detail` |
| `REASON` | 理由 | `String(1000)` | 理由（画面で書いたもの）。**必須** | `reason` |
| `ROW_COUNT` | 書き換えた件数 | `Integer` | 書き換えた件数（途中は、そこまでの件数）。**必須** | `rows` |
| `TOTAL_COUNT` | 書き換える件数 | `Integer` | 書き換える件数。**必須** | `total` |
| `CHANGED_USER` | した人 | `String(255)` | した人のユーザー名。**必須** | `by` |
| `CHANGED_AT` | した日時 | `Date` | 始めた日時。**必須** | `at` |
| `PROGRESS_AT` | 最後に進んだ日時 | `Date` | 最後に進んだ日時（3 分より古い途中の変更は「続きから」で進められる）。**必須** | `beat` |
| `FINISHED_AT` | 終わった日時 | `Date` | 終わった日時（途中は空） | `doneAt` |
| `UNDONE_USER` | 元に戻した人 | `String(255)` | 元に戻した人のユーザー名 | `undoneBy` |
| `UNDONE_AT` | 元に戻した日時 | `Date` | 元に戻した日時 | `undoneAt` |

### `TBL_DATA_CHANGE_ITEM`（データの変更の中身）

設定ファイルの `dataChanges.items`。変更で書き換えた 1 件ずつの、前と後の値。何百件かを 1 行の JSON にまとめる。「元に戻す」と「続きから」が読む。古い変更を元に戻さないと決めたら、その行は消してよい。ただし `REVIEW_START` の行（「新しく増えた項目」を始めたときにあった分類・個体・活動の控え）は消さない（消すと、すべてが新しい項目として出る）。書くのは MIKAGE だけ。

| 属性名 | エイリアス | 型 | 中身 | 役割 |
| --- | --- | --- | --- | --- |
| `ITEM_ID` | 中身ID | `String(64)` | 中身の ID（`DI-XXXXXXXX`）。**必須** | `id` |
| `CHANGE_ID` | 変更ID | `String(64)` | 変更（`TBL_DATA_CHANGE`）の ID。**必須** | `change` |
| `SORT_ORDER` | 順番 | `Integer` | 変更の中で書いた順。**必須** | `order` |
| `TABLE_NAME` | 書き換えたデータ | `String(64)` | 書き換えたデータ（`taxonomy` 分類と個体、`records:…` 観測記録、`alertRules` 通報の条件など）。「新しく増えた項目」の控えは `class`・`member`・`word`。**必須** | `table` |
| `ROW_COUNT` | 件数 | `Integer` | この行にまとめた件数。**必須** | `rows` |
| `ROW_VALUES` | 前と後の値 | `String(100000)` | 前と後の値の JSON（`{ 行の ID: [前, 後] }`。変わる項目だけ）。**必須** | `values` |

### 上の表の名前で作ったときの設定

既定の属性名のある項目（撮像計画・撮像依頼・観測記録・通報・分担・画像の評価・引き継ぎ・イベント・参考情報・関心地域・地点・担当・主たるチーム・結合ルール・衛星とモードの紐付け・衛星の障害情報・地上局・備考の単語集・判読の練習・画像の幾何補正・機能の使われ方・建物台帳・見通し・組織台帳・管理番号リスト・ダッシュボード・判読済み・汎用通知）は URL だけ書けばよい。既定のない項目は `fields` に属性名を書く。URL はサービスに合わせる。

```jsonc
{
  "imageCatalogs": [
    { "label": "衛星画像", "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/0",   // TBL_IMAGE_CATALOG
      "fields": { "id": "IMAGE_ID", "acquired": "ACQUIRED_AT", "registered": "REGISTERED_AT", "systemRegistered": "SYSTEM_REGISTERED_AT",
                  "sensor": "SENSOR", "angle": "OFF_NADIR", "azimuth": "SAT_AZIMUTH", "source": ["COG_URL", "FILE_PATH"],
                  "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY" } }
  ],
  "satelliteCatalogs": [
    { "label": "衛星", "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/1",       // TBL_SATELLITE
      "fields": { "name": "SAT_NAME", "id": "NORAD_ID", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2", "maxOffNadir": "MAX_OFF_NADIR",
                  "minOffNadir": "MIN_OFF_NADIR", "swath": "SWATH", "length": "SCENE_LENGTH", "lookSide": "LOOK_SIDE", "kind": "SENSOR_TYPE",
                  "scenesPerPass": "SCENES_PER_PASS", "minInterval": "MIN_INTERVAL_MIN", "maxPerDay": "MAX_PER_DAY",
                  "shotsPerPass": "SHOTS_PER_PASS", "series": "SERIES", "leadTime": "LEAD_TIME_H", "minSunElevation": "MIN_SUN_ELEVATION",
                  "maxSquint": "MAX_SQUINT", "sensor": "SENSOR", "mode": "SENSOR_MODE", "resolution": "RESOLUTION_M", "system": "SAT_SYSTEM",
                  "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY", "satId": "SAT_ID" } }
  ],
  "sensorCatalogs": [
    { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/2",                         // TBL_SENSOR_MODE
      "fields": { "sensor": "SENSOR", "mode": "SENSOR_MODE", "kind": "SENSOR_TYPE", "maxOffNadir": "MAX_OFF_NADIR", "minOffNadir": "MIN_OFF_NADIR",
                  "swath": "SWATH", "length": "SCENE_LENGTH", "lookSide": "LOOK_SIDE", "scenesPerPass": "SCENES_PER_PASS",
                  "minInterval": "MIN_INTERVAL_MIN", "maxPerDay": "MAX_PER_DAY", "shotsPerPass": "SHOTS_PER_PASS", "leadTime": "LEAD_TIME_H",
                  "minSunElevation": "MIN_SUN_ELEVATION", "maxSquint": "MAX_SQUINT", "resolution": "RESOLUTION_M", "primary": "IS_DEFAULT",
                  "modeId": "MODE_ID" } }
  ],
  "satelliteModes": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/64",                // TBL_SATELLITE_MODE_LINK
  "satelliteAliases": { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/3",       // TBL_SATELLITE_ALIAS
                        "fields": { "satellite": "SAT_NAME", "satId": "SAT_ID", "alias": "ALIAS", "kind": "SENSOR_TYPE" } },
  "requestStores": [
    { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/4",                         // TBL_IMAGING_REQUEST
      "history": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/5",                     // TBL_REQUEST_HISTORY
      "groups": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/21",                     // TBL_REQUEST_GROUP
      "shots": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/22",                      // TBL_REQUEST_SHOT
      "quotas": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/23",                     // TBL_IMAGING_QUOTA
      "quotaShares": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/58",                // TBL_QUOTA_SHARE
      "quotaShareLog": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/59",              // TBL_QUOTA_SHARE_LOG
      "areaChanges": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/34",                // TBL_REQUEST_AREA_CHANGE
      "approvals": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/52" }                 // TBL_REQUEST_APPROVAL
  ],
  "observationStores": [
    { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/6",                         // TBL_OBSERVATION
      "areas": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/7",                       // TBL_OBSERVATION_AREA
      "taxonomyTable": {
        "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/8",                       // TBL_TAXONOMY
        "members": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/38" },                // TBL_TAXONOMY_MEMBER
      "parts": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/48",                      // TBL_OBS_PART
      "reviews": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/49" }                   // TBL_OBS_REVIEW
  ],
  "alertReports": {
    "rules": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/9",                         // TBL_ALERT_RULE
    "geofences": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/10",                    // TBL_ALERT_GEOFENCE
    "namedAreas": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/11",                   // TBL_NAMED_AREA
    "table": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/12",                        // TBL_ALERT_LOG
    "countries": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/20",                    // TBL_COUNTRY
    "formats": [{ "name": "既定" }]
  },
  "assignments": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/13",                    // TBL_ASSIGNMENT
  "imageReviews": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/35",                   // TBL_IMAGE_REVIEW
  "handover": { "table": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/14" },          // TBL_HANDOVER_MEMO
  "events": {
    "layer": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/15",                        // TBL_EVENT
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/16"                         // TBL_EVENT_LINK
  },
  "referenceInfo": {
    "layer": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/36",                        // TBL_REFERENCE_INFO
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/37"                         // TBL_REFERENCE_LINK
  },
  "interests": {
    "points": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/24",                       // TBL_INTEREST_POINT
    "areas": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/25"                         // TBL_INTEREST_AREA
  },
  "featureUse": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/39",                    // TBL_FEATURE_USE
  "buildings": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/42",                          // TBL_BUILDING
    "threeD": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/43",                       // TBL_BUILDING_3D
    "areaLinks": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/44",                    // TBL_BUILDING_AREA_LINK
    "changes": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/45",                      // TBL_BUILDING_CHANGE
    "openings": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/40"                      // TBL_BUILDING_OPENING
  },
  "sight": {
    "targets": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/41"                       // TBL_SIGHT_TARGET
  },
  "organizations": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/46",                          // TBL_ORGANIZATION
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/47"                         // TBL_ORG_LINK
  },
  "satelliteOutages": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/27",              // TBL_SATELLITE_OUTAGE
  "groundStations": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/65",                          // TBL_GROUND_STATION
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/66",                        // TBL_GROUND_STATION_LINK
    "steps": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/67"                         // TBL_PROCESS_STEP
  },
  "glossary": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/28",                      // TBL_GLOSSARY
  "training": {
    "exercises": {
      "exercises": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/29",                  // TBL_TRAINING_EXERCISE
      "answers": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/30",                    // TBL_TRAINING_ANSWER
      "results": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/31"                     // TBL_TRAINING_RESULT
    }
  },
  "imageCorrections": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/32",              // TBL_IMAGE_CORRECTION
  "imageJoins": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/53",                    // TBL_IMAGE_JOIN
  "users": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/54",                         // TBL_USERS
  "imageJoinRules": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/55",                // TBL_IMAGE_JOIN_RULE
  "dashboards": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/56",                    // TBL_DASHBOARD
  "dashboardComments": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/60",             // TBL_DASHBOARD_COMMENT
  "dashboardRevisions": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/61",            // TBL_DASHBOARD_REVISION
  "dashboardMetrics": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/62",              // TBL_DASHBOARD_METRIC
  "dashboardEditing": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/63",              // TBL_DASHBOARD_EDITING
  "tickets": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/70",                          // TBL_TICKET
    "projects": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/68",                     // TBL_TICKET_PROJECT
    "options": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/69",                      // TBL_TICKET_OPTION
    "comments": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/71",                     // TBL_TICKET_COMMENT
    "changes": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/72",                      // TBL_TICKET_CHANGE
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/73",                        // TBL_TICKET_LINK
    "watches": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/74",                      // TBL_TICKET_WATCH
    "works": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/75",                        // TBL_TICKET_WORK
    "plans": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/76",                        // TBL_TICKET_PLAN
    "settings": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/77"                      // TBL_TICKET_SETTING
  },
  "notices": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/78",                       // TBL_NOTICE
  "knowledge": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/79",                          // TBL_KNOWLEDGE
    "links": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/80",                        // TBL_KNOWLEDGE_LINK
    "figures": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/81",                      // TBL_KNOWLEDGE_FIGURE
    "revisions": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/82"                     // TBL_KNOWLEDGE_REVISION
  },
  "dataChanges": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/83",                          // TBL_DATA_CHANGE
    "items": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/84"                         // TBL_DATA_CHANGE_ITEM
  },
  "imageDone": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/57",                     // TBL_IMAGE_DONE
  "namedAreas": {
    "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/11",                          // TBL_NAMED_AREA（共有の関心地域）
    "categories": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/33",                   // TBL_AREA_CATEGORY
    "lists": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/50",                        // TBL_NAMED_AREA_LIST
    "listItems": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/51"                     // TBL_NAMED_AREA_LIST_ITEM
  },
  "aiResultSources": [
    { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/17",                        // TBL_AI_RESULT
      "fields": { "id": "RESULT_ID", "imageId": "IMAGE_ID", "class": "CLASS", "score": "SCORE", "model": "MODEL", "jobId": "JOB_ID",
                  "detectedAt": "DETECTED_AT", "name": "OBJECT_NAME", "kind": "KIND", "activity": "ACTIVITY", "length": "LENGTH_M",
                  "heading": "HEADING", "width": "WIDTH_M", "note": "NOTE" } }
  ],
  "detectionOutputs": [
    { "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/18",                        // TBL_DETECTION
      "fields": { "imageId": "IMAGE_ID", "fileName": "FILE_NAME", "imageTime": "IMAGE_TIME", "detectedAt": "DETECTED_AT", "sentAt": "SENT_AT",
                  "class": "CLASS", "classId": "CLASS_ID", "score": "SCORE", "model": "MODEL", "status": "STATUS", "lon": "LON", "lat": "LAT",
                  "area": "AREA_M2", "length": "LENGTH_M", "width": "WIDTH_M", "angle": "HEADING", "note": "NOTE" } }
  ],
  "geocoders": [
    { "type": "features", "label": "地名", "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/19", "field": ["PLACE_NAME", "PLACE_NAME_KANA", "PLACE_ALIAS"] }  // TBL_PLACE_NAME
  ]
  // editTracking は既定（CREATED_DATE・CREATED_USER・UPDATED_DATE・UPDATED_USER）のままなら書かなくてよい
}
```
