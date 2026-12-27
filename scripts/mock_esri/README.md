# Esri モックサーバー（開発・試験用）

ArcGIS Server / Enterprise がない環境で、プラグインを開発・確認するための **ArcGIS フィーチャーサービスのモック**。Python の標準ライブラリだけで動き、データは SQLite（`data/mock.sqlite`）に保存する（再起動しても残る）。

サーバーとサンプルデータの本体は `mikage/core/training/`（`server.py`・`sample.py`）にあり、プラグインの練習モードも同じものを QGIS の中で動かす（docs/features/screen.md の「練習モード」）。このフォルダの `mock_esri.py` はそれをコマンドで起動するだけ。

プラグイン側は何も変えず、設定ファイルのサービスの URL をモックに向けるだけで切り替わる。

## 起動

```
python scripts/mock_esri/mock_esri.py
```

- 初回はサンプルデータ（下記）と画像（`data/files/catalog/*.tif`）を作る
- 起動のたびに `data/config.mock.jsonc`（モックを指す設定ファイル）を書き出す。QGIS でプラグインの「設定…」→ 設定ファイルにこれを選ぶ
- 要求は 1 行ずつ表示する（where、件数、エラー）。`--quiet` で表示しない
- Windows なら QGIS 付属の Python（OSGeo4W Shell の `python`）でも、ほかの Python 3.9 以降でも動く

| オプション | 内容 |
| --- | --- |
| `--port 8765` | 待ち受けるポート（既定 8765） |
| `--host 0.0.0.0` | ほかの PC から使う（既定は 127.0.0.1 のみ）。`--public-url http://<名前>:8765` で設定ファイルの URL も変える |
| `--data <フォルダ>` | データの置き場所（既定 `scripts/mock_esri/data`） |
| `--reset` | データを消してサンプルから作り直す |
| `--empty` | サンプルの地物を入れない（レイヤーの定義だけ） |
| `--token secret` | トークン必須にする（`token=` か `X-Esri-Authorization: Bearer` で `secret`、または `generateToken` で発行したもの）。プラグインでは「設定…」の表で、このサーバーに認証設定 ESRI-Token（このトークン）を選ぶ（設定ファイルに `token` は書かない） |
| `--services 定義.json` | レイヤーを足す（下記）。複数可 |
| `--no-daily` | Web ツール「日次の計算」（下記）を出さない。設定ファイルの `dailyService` も書かない |
| `--server-logs` | ArcGIS Server のログ（`/arcgis/admin/logs/query`）にも答える（統合データ分析の「ログ分析」の確認用） |
| `--whole-digits PIXEL_Y=5` | 数値の列の整数の桁。超えた値の保存を断り、サーバーのログに `ORA-01438` を書く。複数可 |
| `--clock-ahead 42` | サーバーの時計を 42 秒進める（応答の `Date` とログの時刻） |

```
python scripts/mock_esri/mock_esri.py new-image   # 画像カタログに「いま登録された」画像を 1 件足す（新着通知・外部 AI 結果の確認）
python scripts/mock_esri/mock_esri.py config      # 設定ファイルだけ書き出す
```

`new-image` はサーバーを起動したままでも使える（同じ SQLite に書く）。

## サンプルのサービス

URL は `http://127.0.0.1:8765/arcgis/rest/services/<名前>/FeatureServer/<番号>`。属性名はプラグインの既定値（README の各項目）に合わせてある。

| サービス | 番号 | 中身 | 設定ファイルの項目 |
| --- | --- | --- | --- |
| Catalog | 0 | 画像カタログ（ポリゴン、6 件。東京湾の 512×512 の GeoTIFF、`FILE_PATH` と `COG_URL`。`NOTE` は「横須賀港 定期観測」か「横須賀港 臨時観測（ＥＶ０１）」で、`IMG_ID` とともにフリーワードの対象） | `imageCatalogs` |
| Satellites | 0 | 衛星（OPT-X1・X2 光学、SAR-Y1・Y2 SAR。TLE は起動日の前日元期で生成） | `satelliteCatalogs` |
| Satellites | 1 | SAR-Y のセンサーモード（ストリップマップ・スポットライト・スキャンSAR） | `sensorCatalogs` |
| Satellites | 2 | 衛星名の対応表（OPT-X1 → `OX1, OPTX-01` など 3 行） | `satelliteAliases` |
| Observations | 0 | 観測記録（ポイント、2 件）。`NAMED_AREA_OBJECTID` は属性ルール（下記）で、記録を含むいちばん小さい地名（Alerts/3）の `OBJECTID` が入る。設定ファイルは `rerunRulesOnAreaChange: true`（共有の関心地域を直すと、プラグインがまわりの記録を更新してこのルールを動かす） | `observationStores` |
| Observations | 1 | 分類体系テーブル（`ACTIVITIES` 付き。船舶・航空機・車両・建物に活動） | `observationStores[].taxonomyTable` |
| Observations | 2 | 不可範囲・誤検出（空） | `observationStores[].areas` |
| Observations | 3 | 分類の既知の個体（〇〇級の △△・□□ に別名・番号・拠点・状態） | `observationStores[].taxonomyTable.members` |
| AI | 0 | 外部AIの結果（画像ごとの船と誤検出 1 件） | `aiResultSources` |
| Detections | 0 | AI 結果の転記先（空） | `detectionOutputs` |
| Places | 0 | 地名（横須賀港など 6 件。`NAME`・`NAME_KANA`（読み）・`ALIAS`（別名）） | `geocoders`（`type: "features"`） |
| Requests | 0〜8 | 撮像依頼台帳（3 件）と出力履歴（docs/imaging-requests.md の既定の属性名）、チーム（3 件。第1班のメンバーは起動したユーザー）、撮像の範囲（空。書き出すと入る）、依頼の範囲の変更記録（空。地域の形に合わせると入る）、承認の記録（空）、年間撮像上限（SAR-Y スポットライト 400 枚・4 月から、ストリップマップ 300 枚、OPT-X1 は数えるだけ）、チームの配分（スポットライトの今年: 第1班 150・第2班 150）、配分の記録（空） | `requestStores`（`groups`・`shots`・`areaChanges`・`approvals`・`quotas`・`quotaShares`・`quotaShareLog` も）。日次出力のシステムは `requestExports`（光学 CSV・SAR JSON の 2 つ） |
| Alerts | 0〜4 | 通報条件（3 行、1 行は停止中）・ジオフェンス（横須賀）・通報記録（空）・地名のポリゴン（東京湾 ⊃ 横須賀港 ⊃ 横須賀本港。管理番号 `NAMED_AREA_ID` は `NA-0001`・`NA-0101`・`NA-0102`）・国（日本） | `alertReports`（`rules`・`geofences`・`table`・`namedAreas`・`countries`。フォーマット「速報」（既定）・「English」・「ファイル（タブ区切り）」） |
| Work | 0〜3 | 分担（画像ごとの担当、空）・引き継ぎメモ（空）・画像の評価（空）・判読済み（空。新着画像の「判読済み」で入る） | `assignments`・`handover.table`・`imageReviews`・`imageDone` |
| Events | 0, 1 | イベント（1 件、範囲は横須賀）・イベントの紐付け（空） | `events` |
| Glossary | 0 | 備考の単語集（13 語。船舶の入港・出港・錨泊など、航空機の駐機など、どの大分類にも出す「雲で不明瞭」など。表記ゆれ・よみ・説明つき） | `glossary` |
| Dashboards | 0〜4 | 統合データ分析のダッシュボード・そのコメント・変更履歴・共通の指標・編集中の人（どれも空。ダッシュボードを保存する、コメントを書く、共通の指標を登録する、編集すると入る。書くのは MIKAGE・`python3 -m mikage.core.analysis_server`） | `dashboards`・`dashboardComments`・`dashboardRevisions`・`dashboardMetrics`・`dashboardEditing` |
| Tickets | 0〜9 | チケット管理のチケット（空。番号 `TKT-000001` を振り、ファイルを添付できる）・プロジェクト（1 件「MIKAGE の不具合・要望」、`TP-FEEDBACK`）・状態と種類と部品（開発管理のテンプレート）・コメント・変更の記録・つながり・ウォッチ・作業時間・スプリントとリリース・設定（どれも空） | `tickets`（`feedbackProject` は `TP-FEEDBACK`） |
| Harbor | 0, 1 | 港湾施設（点 4 件、`KIND` 岸壁・灯台・給油）・港の区域（ポリゴン 3 件、`ACTIVE`）。下の Web マップだけが名前を出すサービス | （設定ファイルにない。Web マップから） |

ポータルの Web マップ（模擬サーバーだけ。練習モードにはない）: `http://127.0.0.1:8765/arcgis/sharing/rest/content/items/6d1c0f3e2b8a4c7e9f0a1b2c3d4e5f60`（`/data` で Web マップの JSON）。「港の施設と区域（サンプル）」: 港湾施設（種類ごとの色）・グループ「区域」の港の区域（`ACTIVE = 1`）・地名（非表示）・陰影起伏（タイルのレイヤー。中身はない）。統合データ分析のダッシュボードの重ねるレイヤー（ArcGIS Web マップのレイヤー）の確認用。ポータルのページはこのアイテムだけで、ほかの共有の操作はない

どのレイヤーにも作成者・更新者の記録の属性 `CREATED_DATE`・`CREATED_USER`・`UPDATED_DATE`・`UPDATED_USER` がある（プラグインの `editTracking` の既定の属性名。前のバージョンで作ったデータには起動時に列を足す）。

画像の `FILE_PATH` はこの PC の絶対パス、`COG_URL` はモックの `/files/…`（HTTP の Range に対応。`/vsicurl/` で開ける）。

QGIS の「ArcGIS REST サーバー」接続に `http://127.0.0.1:8765/arcgis/rest/services` を登録すれば、各レイヤーを普通のレイヤーとして開いて編集もできる。ブラウザ版ビューアからも使える（CORS 許可済み）。

## レイヤーを足す・変える

`--services` に次の形の JSON を渡す。同じサービス名・番号のレイヤーがあれば、足りない属性だけ列を足す（データは残る）。作り直すなら `--reset`。

```json
{
  "services": [
    { "name": "MyService",
      "layers": [
        { "id": 0, "name": "巡回記録", "geometryType": "polygon",
          "maxRecordCount": 1000,
          "fields": { "NAME": "string", "COUNT": "integer", "SCORE": "double", "AT": "date",
                      "NOTE": { "type": "string", "length": 4000, "alias": "備考" } },
          "features": [
            { "attributes": { "NAME": "A", "AT": "2026-11-07T00:00:00Z" },
              "geometry": { "rings": [[[139.7, 35.3], [139.8, 35.3], [139.8, 35.4], [139.7, 35.3]]] } } ] },
        { "id": 1, "name": "テーブル", "fields": { "KEY": "string" } }
      ] }
  ]
}
```

- `geometryType`: `point`・`multipoint`・`polyline`・`polygon`（なしでテーブル）
- `attributeRules`: エンタープライズ ジオデータベースの属性ルール（計算ルール）の代わり。`[{ "field": "NAMED_AREA_OBJECTID", "smallestContaining": "Alerts/3" }]` で、追加・更新のたびに、その点を含むいちばん小さいポリゴン（`ACTIVE` が 0 のものは除く）の `OBJECTID` を `field` に入れる（含むものがなければ空。送られた値は使わない）。起動したときにも全部の地物で計算し直す。これだけで、Arcade の式は動かない
- 型: `string`（既定の長さ 255）・`integer`・`smallinteger`・`biginteger`・`double`・`single`・`date`・`guid`、または `esriFieldType…`
- 座標は WGS 84（経度・緯度）で持つ。`inSR`・`outSR`・ジオメトリの `spatialReference` が 3857 / 102100 なら変換する

## 本物との違い

実際の ArcGIS Server の答え方に寄せているが、次は違う。プラグインの不具合を見つけるのに足りるところまで。

- where は SQLite で実行する（`TIMESTAMP '…'`・`DATE '…'`・`CURRENT_TIMESTAMP` は ms に置き換え）。存在しない属性はエラー。関数は UPPER・LOWER・TRIM・CHAR_LENGTH・SUBSTRING・COALESCE など一部だけ
- 範囲の条件（`geometry`）は外接矩形どうしの重なりで判定する（ポリゴンの形までは見ない）
- 日時は UTC の ms で持つ（`dateFieldsTimeReference` は UTC）
- 文字列が属性の長さを超える・型が違う値は、その地物だけ失敗にする（`rollbackOnFailure` が true なら全部戻す）。レイヤーにない属性は無視して、コンソールに表示する
- 統計（`outStatistics`）は `sum`・`count`・`min`・`max`・`avg` と `groupByFieldsForStatistics` だけ（`orderByFields`・`having` は見ない。集まりは集める属性の順に並べる）。`resultOffset` のページングはレイヤーの `supportsPagination`（既定 true）のときだけ
- 添付ファイル・バージョン管理・リレーション・ジオメトリサービス・マップ画像（MapServer の export）・GP サービスはない
- トークンは `--token` のときだけ確認する。ユーザー名とパスワードは確認しない

## テスト

`mikage/tests/test_mock_esri.py`（QGIS なし）と `test_qgis_mock_esri.py`（QGIS の通信で、カタログ検索・画像表示・外部 AI 結果・観測記録と分類・撮像計画・QGIS の ArcGIS プロバイダー）。

## Web ツール「日次の計算」

`http://127.0.0.1:8765/arcgis/rest/services/MikageDaily/GPServer/DailyPlan` で、撮像計画ファイル出力の計算の Web ツール（[docs/daily-webtool.md](../../docs/daily-webtool.md)）の代わりを出す。中で MIKAGE の計算（`day_tool.serve`、ArcGIS Server が公開したツールを動かすのと同じ）を動かす。`uploads/upload`（multipart）・`submitJob`（その場で計算する）・`jobs/<id>`・`jobs/<id>/results/result`・`uploads/<id>/delete` に答える。設定ファイルには `dailyService`（`use: server`）を書くので、統合データ分析の部品「撮像計画ファイル出力」はこのツールで計算する。
