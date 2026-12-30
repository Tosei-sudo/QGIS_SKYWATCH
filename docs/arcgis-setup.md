# ArcGIS 側の準備（テーブルの作成とサービスの公開）

MIKAGE が読み書きする Esri のテーブル・フィーチャクラス（「[Esri 側のテーブル定義](admin/esri-tables.md#esri-側のテーブル定義)」の 21 個）をエンタープライズ ジオデータベースに作り、ポータル（ArcGIS Enterprise）にフィーチャサービスとして公開して、プラグインの設定ファイルまで作るスクリプト。`tools/arcgis/` にある。

| ファイル | 中身 | 使うもの |
| --- | --- | --- |
| `mikage_schema.py` | テーブル・属性の定義（docs/admin/esri-tables.md の表と同じ。テストで照合） | 標準ライブラリだけ |
| `create_tables.py` | テーブル・フィーチャクラスを作る・足りない属性を足す・インデックス・権限 | ArcGIS Pro の ArcPy |
| `publish_service.py` | フィーチャサービスとして公開し、プラグインの設定ファイルを書き出す | ArcPy（公開）、ArcGIS API for Python（サービスの確認） |
| `create_role_groups.py` | 担当ごとのグループをポータルに作り、設定ファイルの `roleGroups` を出す（[担当のグループを作る](#担当のグループを作るcreate_role_groupspy)） | ArcGIS API for Python |
| `import_buildings.py` | 建物のファイル（`tools/osm_buildings.html` が出す）か PLATEAU の CityGML を建物台帳と見通しの建物の表に入れる（[OSM の建物を取り込む](#osm-の建物を取り込む建物台帳見通し)・[PLATEAU の建物を取り込む](#plateau-の建物を取り込む建物台帳見通し)）。`--from-ledger` で台帳の数値から 3D を作り直す（[台帳の数値から 3D を作り直す](#台帳の数値から-3d-を作り直すarcgis-pro)） | ArcGIS Pro の ArcPy |
| `plateau_buildings.py` | PLATEAU の CityGML（建物）を読む（`import_buildings.py --plateau` が使う。データカタログからの取得も） | 標準ライブラリだけ |
| `dashboard_views_oracle.sql` | ArcGIS ダッシュボード用の読み取り専用のビュー 16 本（Oracle。[arcgis-dashboards.md](arcgis-dashboards.md)） | SQL*Plus か SQL Developer |

どれも ArcGIS Pro に付いている Python（`propy.bat`）で動く（ArcGIS Pro 3.x で書いた。2.9 以前は未確認）。`.py` のファイルは同じフォルダに置く（`import_buildings.py` は `mikage_schema.py` と `plateau_buildings.py` を読む）。

```bat
set PROPY="C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat"
```

## 1. テーブルを作る（`create_tables.py`）

データ所有者（テーブルを持つユーザー、例 `MIKAGE`）で接続した `.sde` を ArcGIS Pro で作っておき（「データベース接続の作成」）、それを渡す。

```bat
%PROPY% create_tables.py --workspace C:\gis\connections\mikage_owner.sde --sr 6668 ^
    --grant-view MIKAGE_VIEWER --grant-edit MIKAGE_EDITOR
```

| オプション | 中身 |
| --- | --- |
| `--workspace` | 作る先。`.sde`（試しならファイル ジオデータベース `.gdb` も可） |
| `--sr` | フィーチャクラスの座標系の EPSG。既定 4326（WGS 84）。JGD2011 なら 6668。プラグインは何でも読める（サーバーが変換する） |
| `--tables` / `--skip` | 作るテーブルだけ / 作らないテーブル（ほかのシステムが作る `TBL_IMAGE_CATALOG` など） |
| `--geometry` | 形状を変える: `TBL_AI_RESULT=POINT`・`TBL_DETECTION=POINT`（既定はポリゴン）、`TBL_EVENT=NONE`・`TBL_REQUEST_HISTORY=NONE`（範囲なしのテーブル）、`TBL_PLACE_NAME=POLYGON` |
| `--no-edit-tracking` | 作成者・更新者の 4 属性（`CREATED_DATE`・`CREATED_USER`・`UPDATED_DATE`・`UPDATED_USER`）を足さない |
| `--grant-view` / `--grant-edit` | データベースのユーザー・ロールに権限を付ける。編集は書き込みのテーブル（観測記録・撮像依頼など。衛星カタログ・センサーモード・衛星名の対応表も `tools/satellite_editor.html` で直すので書き込み）だけで、読みのテーブル（画像カタログなど）は閲覧だけ |
| `--dry-run` | 何をするかだけ出す |

**何度実行してもよい。** 2 回目からは、ないテーブル・属性・インデックスだけを足す。既にある属性の型・長さが表と違っていても変えず（データを壊さないため）、最後に「表と違うところ」として出す。表にない属性は消さない。プラグインを新しくして属性が増えたら、もう一度実行すれば足りない属性だけ足される。

**使われている表には属性を足せない。** 既にある表に属性・インデックスを足すには、その表の排他のスキーマのロックが要る。公開したサービス・ArcGIS Pro の地図や属性テーブル・ほかの接続がその表を使っていると取れない（`ERROR 000464`）。取れなかった表は飛ばして次の表へ進み、最後に「変えられなかった表」として一覧に出して終了コード 1 で終わる。使っているものを止めてから、もう一度実行する（[うまくいかないとき](#うまくいかないとき)）。`--dry-run` でも、足すものがある表のロックが今取れるかを確かめられる。

作るもの:

- テーブル・フィーチャクラス（名前は `TBL_…`、エイリアスは日本語の名前）と、[テーブル定義](admin/esri-tables.md)の表のとおりの属性（名前・エイリアス・型・長さ）
- ID で引く属性と日時の範囲で引く属性の属性インデックス（`OBS_ID`・`IMAGE_ID`・`UPDATED_AT`・`REPORTED_AT` など。名前 `IX_<テーブル>_<属性>`。一覧と使い道は README の[推奨のインデックス](admin/esri-tables.md#推奨のインデックス)）
- ファイルを添付できる表（`mikage_schema.py` の `attachments=True`）の添付。グローバル ID を足してから有効にし、中身の表 `〈表の名前〉__ATTACH` にも `--grant-view`・`--grant-edit` の権限を付ける。有効にできなくても表のほかの部分は使え、「表と違うところ」に出る（もう一度実行すると、添付だけやり直す）
- バージョン対応・アーカイブ・ArcGIS の編集者トラッキングは付けない（プラグインはバージョン対応なしの編集で、作成者・更新者は自分で 4 属性に書く）

4000 を超える長さの文字列（`TBL_TAXONOMY.SPECS`・`TBL_HANDOVER_MEMO.TEXT` など）は、Oracle では CLOB になる（ArcGIS が決める）。日本語を入れるので、データベースの文字コードは Unicode に。

## 2. サービスを公開する（`publish_service.py publish`）

前提:

1. ジオデータベースが、ポータルとフェデレーションしたサーバーの**データストアに登録**してある（参照で公開する。データはコピーしない）。ArcGIS Pro の「共有」→「データストアの管理」か、Server Manager で登録する
2. 公開に使う `.sde`（登録したものと同じデータベース。公開用ユーザーで接続し、そのユーザーに `--grant-edit` で権限を付けておく）
3. 空の ArcGIS Pro プロジェクト（「新しいプロジェクト」→「マップ」で作って保存したもの）。スクリプトは中に地図 `MIKAGE_SERVICE` を作り直して使い、ほかの地図には触れない
4. 公開の権限のあるポータルのアカウント

```bat
%PROPY% publish_service.py publish ^
    --workspace C:\gis\connections\mikage_publisher.sde ^
    --aprx C:\gis\mikage_publish\mikage_publish.aprx ^
    --portal https://gis.example/portal --server https://gis.example/server ^
    --service MIKAGE --groups MIKAGE利用者 --config C:\gis\mikage.config.json
```

| オプション | 中身 |
| --- | --- |
| `--portal` / `--server` | ポータルの URL / フェデレーションしたサーバーの URL |
| `--user` / `--password` | ポータルのアカウント。`--user` を省くと ArcGIS Pro でサインインしているアカウント。パスワードは省くと環境変数 `MIKAGE_PORTAL_PASSWORD` か入力 |
| `--service` / `--folder` | サービス名（既定 `MIKAGE`）/ サーバー・ポータルのフォルダ |
| `--tables` / `--skip` | 公開するテーブルだけ / 公開しないテーブル |
| `--groups` / `--share-org` | 共有するグループ / 組織に共有する |
| `--max-records` | 1 回の問い合わせで返す上限（既定はサーバーの既定 2000） |
| `--config` | 書き出す設定ファイル（省略すると画面に出す） |
| `--no-verify` | 証明書を確かめない（社内の自己署名証明書のとき） |

すること:

1. 地図 `MIKAGE_SERVICE` にテーブルを一覧の順に入れ、レイヤー名を `TBL_…` にする。レイヤー番号を一覧の順（0 = `TBL_IMAGE_CATALOG` … 19 = `TBL_PLACE_NAME`、20 = `TBL_COUNTRY`、21 = `TBL_REQUEST_GROUP`、22 = `TBL_REQUEST_SHOT`、README の設定の例と同じ番号。あとから足したテーブルは一覧の最後なので、前からのレイヤー番号は変わらない。26 は 2026-12-24 になくした担当の表の番号で、空けておく）に固定する（「一意の数値 ID の割り当てを許可」）
2. マップ イメージ レイヤーとして共有するドラフトを作り、フィーチャ アクセスを有効にして、機能を `Query,Create,Update,Delete,Uploads,Editing` にする（プラグインは追加・更新・削除をする）。データは参照（コピーしない）
3. 同じ名前のサービスがあれば上書きして公開する（何度実行してもよい）
4. 公開したサービスを ArcGIS API for Python で読み、レイヤー名と番号からプラグインの設定ファイル（docs/admin/esri-tables.md 「上の表の名前で作ったときの設定」と同じ形）を書く

書き出した設定ファイルは、ほかの設定（`baseMaps`・`requestExports` など）を足してから利用者に配る。既に設定ファイルがあるなら、出てきた URL の部分だけ写せばよい。

### 公開済みのサービスから設定ファイルだけ作る（`publish_service.py config`）

サービスを手で公開したときや、番号を確かめたいとき。レイヤー名が `TBL_…`（`所有者.TBL_…` も可）のレイヤーを拾う。

```bat
%PROPY% publish_service.py config --url https://gis.example/server/rest/services/MIKAGE/FeatureServer ^
    --portal https://gis.example/portal --config C:\gis\mikage.config.json
```

## 担当のグループを作る（`create_role_groups.py`）

[担当](features/screen.md#担当と使える機能rolegroups)ごとのグループをポータルに 7 つ作る（「MIKAGE 撮像計画の担当」「MIKAGE 管理者」など。2026-12-24）。グループを作れる**管理用のアカウント**で 1 回だけ実行する（所有者は自分のグループから抜けられないので、ふだん MIKAGE を使う人のアカウントは避ける）。

```bat
%PROPY% create_role_groups.py --portal https://gis.example/portal --user mikage_admin
```

- グループは、組織の人が見つけて招待・承認なしで参加できる設定。コンテンツを入れられるのは所有者と管理者だけ
- 最後に出る `roleGroups` を設定ファイルに書き写す。利用者は次の起動で、今選んでいる担当のグループに自動で入る（一人ずつ招待する作業は要らない）
- 参加には、ポータルのロールの「組織のグループに参加」の権限（Join organizational groups。既定のロールにはどれにもある。独自のロールを使っているなら確かめる）と、設定ファイルの [`signIn`](admin/config-file.md#サインインsignin)（`iwa` か `saml`）が要る
- 何度実行してもよい（同じ名前のグループがあればそれを使い、自分で参加できない設定なら知らせる）。`--dry-run` で作るものだけ、`--prefix` で名前の頭（既定 `MIKAGE`）、`--no-verify` は証明書を確かめない。`--user` を省くと ArcGIS Pro でサインインしているアカウント
- グループの名前はあとで変えてよい（ID でつなぐ）。管理者だけ招待制にするなど、参加の設定もポータルで変えられる
- 前の担当の表 `TBL_USER_ROLE` は使わない。全員の MIKAGE を新しくしたあとに削除してよい（自動の参加は各自の PC に残っている担当で行うので、表は読まない。サービスからは次の `publish_service.py publish` で外れ、ほかの表の番号は変わらない）

## 3. 撮像予定（採否）のダッシュボード

依頼した人が「その日の計画に採用されたか」を ArcGIS Enterprise のダッシュボードで見るための作り方。依頼の件数で数える・撮像済みを採用に含めるなどを足した改良版（P1）と、ほかの撮像計画・観測結果・地名のダッシュボード・そのためのビューは [arcgis-dashboards.md](arcgis-dashboards.md)。日ごとの撮像予定は出力履歴（`TBL_REQUEST_HISTORY`）の対象日の行で、プラグインの「撮像予定」ドックと同じものを見る（[docs/imaging-requests.md](imaging-requests.md) の §20）。台帳（`TBL_IMAGING_REQUEST`）は計画立案の材料なので使わない。

| 属性 | 中身 | ダッシュボードでの使い方 |
| --- | --- | --- |
| `TARGET_DATE` | 対象日（日本時間 0 時の日付型） | 日付セレクターで絞る・日ごとのグラフ |
| `RESULT` | `採用`（システムに出した）・`見送り`・`要求外`（システムが依頼なしで計画したもの） | 出したか・要求外か |
| `ADOPTION` | システムの採否: `採用`・`不採用`・`不明`（要求外は `採用`） | 計画に入ったか。`不明` は採否の分からないもの（画像が入れば `採用` になる） |
| `CAPTURED` | `未判定`・`撮像済み`・`未撮像` | 撮れたか |
| `REQUEST_GROUP` | 書き出したときのチーム（2026-11-11 に追加。空はチームなし） | カテゴリ セレクターで自分のチームだけを見る |
| `REQ_NAME`・`MANAGEMENT_NO`・`REQUESTER`・`SYSTEM`・`SATELLITE`・`PLANNED_AT`・`ADOPTION_REASON`・`REASON` | 名称・番号・依頼者・システム・衛星・撮像予定日時・理由 | 一覧・ポップアップ |
| 形状（ポリゴン） | 依頼の範囲（要求外は結果ファイルか手で描いた範囲） | 地図 |
| `SHOT_ID` | その依頼を撮る撮像（`TBL_REQUEST_SHOT` の `SHOT_ID`。まとめた依頼は同じ値。2026-11-11 に追加） | 撮像の範囲と結び付ける |
| `PART_NO` | 広い範囲を衛星で分担したときの何番目のショットか（1, 2 …。範囲全体の行は空。2026-11-12 に追加）。行の範囲はそのショットの部分 | 一覧・ポップアップでショットを分ける。依頼ごとに数えるときは `REQ_ID` と `TARGET_DATE` でまとめる |
| `OCCURRENCE` | 1 日に何回も撮る依頼の何回目か（1, 2 …。1 日 1 回の依頼は 1。2026-11-11 に追加） | 一覧・ポップアップで回を分ける。依頼ごとに数えるときは `REQ_ID` と `TARGET_DATE` でまとめる |

撮像の範囲（`TBL_REQUEST_SHOT`、2026-11-11 に追加）は、書き出したファイルの 1 行ごとのポリゴン（撮るシーンの外形。まとめた行はファイルに書いた、まとめた依頼を囲むパスに平行な四角）。依頼の範囲（出力履歴）と別のレイヤーなので、Web マップに両方を入れ、撮像の範囲は塗りなしの破線にすると、依頼ごとの範囲とまとめて撮る範囲を重ねて見られる。属性は `TARGET_DAY`・`TARGET_DATE`・`SYSTEM`・`SATELLITE`・`PASS_TIME`（撮像時刻）・`REQ_IDS`（まとめた依頼）・`REQ_COUNT` など（README 「`TBL_REQUEST_SHOT`」）。

「その日の計画に入ったもの」は `ADOPTION` = `採用`（要求外を含む）。依頼だけなら、さらに `RESULT` = `採用`。

### 数値の桁数を広げる

Oracle の数値の列には桁数（精度 = 全部の桁、スケール = 小数の桁）があり、整数の桁（精度 − スケール）を超える値の保存は `ORA-01438`（この列に許容される指定精度より大きな値です）で断られる。小数の桁を超えた分は断られずに丸まる。Oracle 19c のエラーには列の名前が出ない。

- `create_tables.py` が作る `Double` は `NUMBER(38,8)` で、桁は足りる
- ArcGIS Pro 3.2〜3.6 の画面（フィールド ビュー・作成ウィザード）で作ると、`Double` は精度 7・スケール 1、`Float` は精度 6・スケール 1 になる（[BUG-000163813](https://support.esri.com/en-us/bug/when-adding-a-new-field-of-data-type-which-doubles-to-a-bug-000163813)・[BUG-000172505](https://support.esri.com/en-us/bug/a-feature-class-created-in-arcmap-with-default-precisio-bug-000172505)、Esri の扱いは「仕様」）
- 観測記録（`TBL_OBSERVATION`）で値がいちばん大きいのは画素位置の `PIXEL_X`・`PIXEL_Y`（大きな画像では数万〜十数万）。長さ・幅・向き・確信度は整数 3 桁まで。画像の中の点でも、`NUMBER(6,2)` なら 10,000 画素から、`NUMBER(7,2)` なら 100,000 画素から保存できない。`NUMBER(7,1)`（Pro の画面の既定）なら 999,999.9 まで入るので、画素位置は断られない（MIKAGE は ±999,999 以上の画素位置を送らない）。小数は 1 桁に丸まる

今の桁数は、表を持つユーザーで次の SQL を流すと分かる（読むだけ）:

```sql
SELECT column_name, data_precision, data_scale, data_precision - data_scale AS whole_digits
  FROM user_tab_columns
 WHERE table_name = 'TBL_OBSERVATION' AND data_type = 'NUMBER'
 ORDER BY whole_digits;
```

`create_tables.py --dry-run` でも、桁の足りない `Double` の属性が「桁数が足りない」と出る。

足りない列は、同じ名前で桁の足りる列に作り直す。ジオデータベースの表の形を SQL（`ALTER TABLE`）で変えるのは Esri が勧めていないので、ArcGIS Pro の Python で行う。先にデータベースのバックアップを取り、MIKAGE のサービスを停止する（[属性を足す](#属性を足すポリゴンにする)と同じ順）。`PIXEL_X`・`PIXEL_Y` の例:

```python
import arcpy
table = r"C:\gis\connections\mikage_owner.sde\TBL_OBSERVATION"
for name, alias in (("PIXEL_X", "画素X"), ("PIXEL_Y", "画素Y")):
    new = name + "_W"
    arcpy.management.AddField(table, new, "DOUBLE", 38, 8, field_alias=alias, field_is_nullable="NULLABLE")
    arcpy.management.CalculateField(table, new, f"!{name}!", "PYTHON3")
    arcpy.management.DeleteField(table, name)
    arcpy.management.AlterField(table, new, new_field_name=name, new_field_alias=alias)
```

終わったら上の SQL で 38・8 になったことを確かめ、`publish_service.py publish` で上書き公開する。保存できなかった記録は MIKAGE の「送信待ちの一覧」に残っているので、公開のあとに送り直せる。（この手順は実物の ArcGIS Enterprise ではまだ確かめていない。）

### 属性を足す・ポリゴンにする

既にテーブルを作ってあるなら、プラグインを新しくしてから `create_tables.py` をもう一度実行する（足りない属性だけ足す）。参照で公開したサービスは属性を足しただけでは見えないので、続けて `publish_service.py publish` で上書き公開する（レイヤー番号は変わらない）。

公開したサービス（MIKAGE）が表をつかんでいると属性を足せないので、次の順にするのが確実:

1. ArcGIS Server Manager で MIKAGE のサービスを停止する（どのみち上書き公開で一度止まる）。ArcGIS Pro で MIKAGE の表を入れた地図（`publish_service.py` に渡した `.aprx` も）は閉じる
2. `create_tables.py` を実行する（最後に「変えられなかった表」が出なければよい）
3. `publish_service.py publish` で上書き公開する（公開したサービスは動き出す）

出力履歴は形状なしのテーブルで作っていたので、地図に出すならポリゴンのフィーチャクラスで作り直す（`create_tables.py` は既にある表の形状を変えず、形状が違うと警告だけを出す。形状なしのまま使うなら `--geometry TBL_REQUEST_HISTORY=NONE` で警告を止める。プラグインはどちらでも動き、形状なしなら「撮像予定」ドックは台帳の範囲で描く）。作り直すときは、ArcGIS Pro で古い表の名前を変えて `create_tables.py --tables TBL_REQUEST_HISTORY` で作り、「追加（Append）」で古い行を入れてから公開し直す（古い行には形状がない）。

前からある行には `TARGET_DATE` が空なので、過去の日もグラフに出すなら ArcGIS Pro の「フィールド演算」で一度だけ埋める（式の種類 Python）。サービスの日付のタイムゾーンを既定（UTC）のままにしているとき、日本時間の 0 時は UTC の前日 15 時:

```python
datetime.datetime.strptime(!TARGET_DAY![:10], "%Y-%m-%d") - datetime.timedelta(hours=9)
```

古い行の `REQ_NAME`・`MANAGEMENT_NO`・`REQUESTER`・`REQUEST_GROUP` も要るなら、`REQ_ID` で台帳をテーブル結合してからフィールド演算で写す（`REQUEST_GROUP` は台帳・出力履歴とも、プラグインを新しくして `create_tables.py` をもう一度実行すれば足される。チームのテーブル `TBL_REQUEST_GROUP`・撮像の範囲 `TBL_REQUEST_SHOT` と出力履歴の `SHOT_ID` も作られる）。`ADOPTION` が空の古い行（`RESULT` が `採用`）は `不明` と同じに扱う。

### 作り方（例）

1. Map Viewer で Web マップを作り、`TBL_REQUEST_HISTORY` を入れる。シンボルは「個別値」で `ADOPTION`（採用 = 緑、不明 = 青、不採用 = 赤、その他（見送り） = 灰）。要求外を分けて見せるなら、同じレイヤーをもう一度入れて `RESULT` = `要求外` で絞り、紫に。ポップアップに `REQ_NAME`・`MANAGEMENT_NO`・`SYSTEM`・`SATELLITE`・`ADOPTION`・`PLANNED_AT`・`ADOPTION_REASON`・`CAPTURED`
2. ダッシュボードを作り、要素を置く:

| 要素 | データ | 設定 |
| --- | --- | --- |
| 日付セレクター「対象日」 | — | 既定値「今日」（翌日の計画を前日に見るなら「明日」も選べるように）。アクションで下の要素と地図を `TARGET_DATE` で絞る |
| インジケーター「計画に入った」「不明」「不採用」「見送り」 | `TBL_REQUEST_HISTORY` | フィルター `ADOPTION` = `採用`（順に `不明`・`不採用`、見送りは `RESULT` = `見送り`）、統計 = 件数 |
| インジケーター「うち要求外」 | `TBL_REQUEST_HISTORY` | フィルター `RESULT` = `要求外` |
| 円グラフ「システム別」 | `TBL_REQUEST_HISTORY` | カテゴリ `SYSTEM`、フィルター `ADOPTION` = `採用` |
| テーブル（または リスト）「その日の計画」 | `TBL_REQUEST_HISTORY` | 列 `ADOPTION`・`REQ_NAME`・`MANAGEMENT_NO`・`SYSTEM`・`SATELLITE`・`PLANNED_AT`・`REQUESTER`・`ADOPTION_REASON`・`CAPTURED`。並べ替え `PLANNED_AT` |
| マップ | 1. の Web マップ | 日付セレクターで絞る（撮像の範囲 `TBL_REQUEST_SHOT` も `TARGET_DATE` で同じように絞る） |
| 系列グラフ「日ごとの採否」 | `TBL_REQUEST_HISTORY` | カテゴリ `TARGET_DATE`（日単位）、系列を `ADOPTION` で分ける、フィルター `TARGET_DATE` が過去 30 日 |
| カテゴリ セレクター「チーム」 | `TBL_REQUEST_HISTORY` の `REQUEST_GROUP`（グループの一覧を `TBL_REQUEST_GROUP` の `GROUP_NAME` から出してもよい） | 自分のチームの依頼だけを見る。「なし」を許可、既定は「すべて」。アクションで上の要素と地図を `REQUEST_GROUP` で絞る |
| カテゴリ セレクター「依頼者」（任意） | `TBL_REQUEST_HISTORY` の `REQUESTER` | 自分の依頼だけを見る |

- 採否はプラグインの「撮像予定」ドックで入れる（システムの結果ファイルの取り込みか手入力）。分からないものは `不明` のままで、画像が入って撮像済みになったら `採用` になる（`ADOPTION_SOURCE` = `画像の入着`）。
- 同じ対象日・システムを書き出し直すと、そのシステムの未判定の行（採否も）は置き換わる（要求外の行は残る）。
- 日付型は UTC で保存している（日本時間の 0 時 = 前日 15 時 UTC）。ダッシュボードはブラウザーの時刻（日本時間）で日を分けるので、そのままで日本時間の日になる。

## 属性ルール（記録の地名の OBJECTID）

観測記録の `NAMED_AREA_OBJECTID`（2026-11-17 に追加）は、記録の点を含む地名（`TBL_NAMED_AREA`）の `OBJECTID`。**プラグインは書かず**、エンタープライズ ジオデータベースの属性ルール（計算ルール）で入れる。組織内の管理番号は地名の側の `NAMED_AREA_ID`（同じ日に追加）に持つ。

`create_tables.py` をもう一度実行すると、この 2 つの属性と属性インデックス（`IX_OBSERVATION_NAMED_AREA_OBJE`・`IX_NAMED_AREA_NAMED_AREA_ID`）が足される。属性ルールそのものは作らないので、ArcGIS Pro で足す:

1. `TBL_OBSERVATION` にグローバル ID を足す（「グローバル ID の追加」。属性ルールに要る。プラグインは使わない）
2. `TBL_OBSERVATION` の「属性ルール」で計算ルールを足す: フィールド `NAMED_AREA_OBJECTID`、トリガー「挿入」「更新」、式は下の例
3. サービスを上書き公開する（`publish_service.py publish`。式が読む `TBL_NAMED_AREA` も同じサービスに入れておく）

式の例（Arcade。記録を含む地名のうち、いちばん小さいもの。プラグインの通報の `place` と同じ選び方で、`ACTIVE` が 0 のものと、用途 `AREA_USE` が `関心地域` だけのもの（共有の関心地域。2026-11-24 から）は使わない）:

```js
var areas = FeatureSetByName($datastore, "MIKAGE.TBL_NAMED_AREA", ["OBJECTID", "ACTIVE", "AREA_USE"], true);
var best = null;
var smallest = -1;
for (var a in Intersects(areas, Geometry($feature))) {
    if (!IsEmpty(a.ACTIVE) && a.ACTIVE == 0) {
        continue;
    }
    if (a.AREA_USE == "関心地域") {
        continue;
    }
    var size = Area(a);
    if (smallest < 0 || size < smallest) {
        best = a.OBJECTID;
        smallest = size;
    }
}
return best;
```

- `MIKAGE.` はデータ所有者（エンタープライズ ジオデータベースでは所有者付きの名前。ファイル ジオデータベースで試すなら `TBL_NAMED_AREA`）。面積は比べるだけなので、座標系の単位のままでよい
- プラグインは記録を保存するとき `NAMED_AREA_OBJECTID` を送らない（ほかの属性と位置だけを送る）ので、ルールが入れた値を消さない。位置を動かした記録は「更新」のトリガーで入れ直される
- 地名のポリゴンを直しても、ジオデータベースは前からある記録の値を変えない（記録が保存されたときに計算する）。設定ファイルの観測記録の保存先に `"rerunRulesOnAreaChange": true` を書くと、プラグインで地域を保存したあと（「共有」のタブの保存・取り込み・一括編集。形・有効・用途が変わった地域と、新しい地域）、プラグインがまわりの記録を値を変えずに更新し、このルールを動かす（[地域を直したときに記録のルールを動かす](#地域を直したときに記録のルールを動かす)）
- ArcGIS Pro・Portal で地名を直したときは、プラグインの「共有」のタブで地域を選んで「その他 ▸ 観測記録の属性ルールを動かす…」。全部の記録を入れ直すなら、同じ式を ArcGIS Pro の「フィールド演算」（Arcade）で `TBL_OBSERVATION` の `NAMED_AREA_OBJECTID` に一度かける
- `OBJECTID` は地名のデータを入れ直す（消して追加し直す）と変わる。そのときも上のフィールド演算で入れ直す
- プラグインの「データ分析」で観測記録と地名のポリゴンを結合すると、キーの候補に `NAMED_AREA_OBJECTID` = `OBJECTID` が出る（地名ごとの記録の件数などを `NAMED_AREA_ID` つきで数えられる）
- ArcGIS のダッシュボードで地名ごとに見るなら（いつもと違う地名・管理番号で開く地名カルテ・地名の付け方の点検）、[arcgis-dashboards.md](arcgis-dashboards.md#地名系)

- 2026-11-24 より前にこのルールを作った環境は、式を上のものに替える（`AREA_USE` の 2 行。属性がなければ `create_tables.py` をもう一度実行して足す）。替えないと、記録が共有の関心地域の中にあるとき、その関心地域が記録の地名になる

### 地域を直したときに記録のルールを動かす

2026-12-08 から。観測記録の保存先（`observationStores`）に `"rerunRulesOnAreaChange": true` を書くと、プラグインで地名・共有の関心地域を保存したあと、まわりの観測記録を**値を変えずに更新**する。記録の「更新」のトリガーの属性ルール（上の `NAMED_AREA_OBJECTID` や、管理者が足したほかのルール）がサーバーで動き、地域の新しい形・有効・用途で計算し直される。

```json
"observationStores": [
  { "label": "観測記録", "url": "https://gis.example.jp/server/rest/services/MIKAGE/FeatureServer/0",
    "rerunRulesOnAreaChange": true }
]
```

- いつ: 「共有」のタブのフォームの保存（新しい地域、形・有効・用途を変えたとき）、取り込みとその取り消し、一括編集（有効・用途）とその「元に戻す」
- どの記録: 地域の前の形か今の形の中の記録と、`NAMED_AREA_OBJECTID` がその地域の記録（削除の印のあるものは除く）
- 何を送る: `applyEdits` の更新で、`OBJECTID` と `OBS_ID`（今の値のまま）だけ。ほかの属性・形・作成者・更新者の 4 属性は送らない。100 件ずつ。2,000 件を超えるときはプラグインが件数を出して確かめる
- ArcGIS Pro・Portal で直した地域は、プラグインの「共有」のタブで地域を選び「その他 ▸ 観測記録の属性ルールを動かす…」（件数を確かめてから同じように更新する）
- ArcGIS Enterprise 11.3 には属性ルールのトリガー フィールドがない（11.4 から）ので、値の変わらない更新でも「更新」のルールが動く。11.4 以降でトリガー フィールドを絞ると、この更新ではルールが動かないことがある。絞るなら、地域を直して記録の値が変わるかを確かめる
- 記録のルールの式が `$originalFeature` と比べて「形が変わっていなければ計算しない」ようにしていると、この更新では計算し直さない（上の式の例はいつも計算する）
- 観測記録のサービスで所有者ベースのアクセス制御（自分の地物だけ更新できる）を使っていると、ほかの人の記録は更新できない（プラグインは失敗の件数と理由を出す）
- 本物のサーバーでは、はじめに 1 つの地域で確かめる: 記録の点が外に出るように地域の形を直して保存し、その記録の `NAMED_AREA_OBJECTID` が変わったかを ArcGIS Pro で見る

## 属性ルール（地名の管理番号の自動付番）

地名（`TBL_NAMED_AREA`）の管理番号 `NAMED_AREA_ID` は、すべての行に付け、重ならないようにする（2026-11-24 tsudo「自動採番が欲しい」「全てに付番すること」。共有の関心地域と依頼・記録の紐付けに使う）。形は `NA-000123`（設定ファイルの `namedAreas.idPrefix`・`idDigits` で変えられる。変えたら下のスクリプトにも同じ値を渡す）。

`tools/arcgis/named_area_ids.py`（ArcGIS Pro の Python、データ所有者の .sde）が、まとめて作る。何度実行してもよい:

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" named_area_ids.py --workspace C:\gis\connections\mikage_owner.sde
```

1. 管理番号が空の行に、`OBJECTID` の順で、今ある `NA-` の番号のいちばん大きいものの次から番号を付ける（地名だけの行も。重なっている番号があれば一覧で出すので、直してからもう一度）
2. Oracle のシーケンス `SEQ_NAMED_AREA_ID` を、その次の番号から作る（`CreateDatabaseSequence`）
3. `TBL_NAMED_AREA` にグローバル ID を足し、属性ルールを 2 つ足す:
   - 計算ルール `MIKAGE_NAMED_AREA_ID`（トリガー「挿入」「更新」、フィールド `NAMED_AREA_ID`）: 空なら `'NA-' + Text(NextSequenceValue('MIKAGE.SEQ_NAMED_AREA_ID'), '000000')`。手で入れた番号はそのまま
   - 制約ルール `MIKAGE_NAMED_AREA_ID_UNIQUE`（「挿入」「更新」）: ほかの行と同じ番号（大文字・小文字は区別しない）なら保存させない
   - 表に書き込めるユーザー・ロールに、シーケンスを使う権限も付ける（[識別符号](#識別符号を付ける)と同じ）
4. サービスを上書き公開する（`publish_service.py publish`）。プラグインの「関心地域・地点」の「共有」で保存した行にも、ArcGIS Pro・Portal で足した行にも番号が付く

- `--dry-run` で何をするかだけ、`--fill-only` で空の行に番号を付けるだけ（シーケンス・ルールなし。ファイル ジオデータベースで試すときも番号だけ）
- ルールがなくてもプラグインは番号を付ける（保存の後に、いちばん大きい番号の次を書き、もう一度重なりを確かめる。2 台が同時に付けたら `OBJECTID` の大きい行が次の番号に）。ルールがあれば ArcGIS Pro で足した行にも付き、同時の保存でも重ならない
- 手で `NA-` の番号を先の値まで入れると、シーケンスがその番号に追いついたとき制約ルールで保存が止まる。そのときは管理番号を空にして保存し直す（次の番号が付く）か、シーケンスを進める
- 番号を付けた地名は、通報フォーマットの `place.id`・`places.id` に今まで空だった番号も出るようになる

## 前からある記録に衛星名を入れる（任意）

観測記録・不可範囲の `SATELLITE`（衛星名、2026-11-20 に追加）は、プラグインを新しくして `create_tables.py` をもう一度実行すると 2 つのテーブルに足される（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。プラグインが入れるのは新しい記録・範囲と、直して保存した記録だけで、**前からある記録は空のまま**（ダッシュボードでは「（衛星不明）」）。画像カタログの画像の記録は、画像 ID でカタログと結べば一度に埋められる。カタログ外の画像（画像 ID がファイル名）の記録は、その画像を開いて「衛星不明（入力）」で入れると、その画像の空の記録・範囲に入る。

SQL で埋める（データ所有者で接続。`create_tables.py` で作ったテーブルはバージョン対応・アーカイブなしなので、そのまま更新してよい）。`TBL_IMAGE_CATALOG`・`IMAGE_ID`・`SENSOR` は設定ファイルの `imageCatalogs[].fields`（`id`・`sensor`）に合わせ、ほかのスキーマのテーブルなら所有者を付ける:

```sql
UPDATE TBL_OBSERVATION o
   SET o.SATELLITE = (SELECT MAX(c.SENSOR) FROM TBL_IMAGE_CATALOG c WHERE c.IMAGE_ID = o.IMAGE_ID)
 WHERE o.SATELLITE IS NULL
   AND EXISTS (SELECT 1 FROM TBL_IMAGE_CATALOG c WHERE c.IMAGE_ID = o.IMAGE_ID AND c.SENSOR IS NOT NULL);

UPDATE TBL_OBSERVATION_AREA a
   SET a.SATELLITE = (SELECT MAX(c.SENSOR) FROM TBL_IMAGE_CATALOG c WHERE c.IMAGE_ID = a.IMAGE_ID)
 WHERE a.SATELLITE IS NULL
   AND EXISTS (SELECT 1 FROM TBL_IMAGE_CATALOG c WHERE c.IMAGE_ID = a.IMAGE_ID AND c.SENSOR IS NOT NULL);

COMMIT;
```

- `UPDATED_AT`（修正日時）は変えない。プラグインはこの日時でほかの人の変更を見分けるので、変えると開いている人の画面で「ほかの人が更新した」記録になる。開いている人には、画像を替えるか「最新を取得」で入る
- テーブルをバージョン対応にした・アーカイブを付けたときは SQL で直接更新しない。ArcGIS Pro で `TBL_OBSERVATION` に `TBL_IMAGE_CATALOG` を `IMAGE_ID` で「テーブル結合」し、`SATELLITE` が空の行を選んでから「フィールド演算」で `SATELLITE` = `!TBL_IMAGE_CATALOG.SENSOR!`（不可範囲も同じ）
- 衛星名の書き方は画像カタログのセンサーのまま（プラグインもカタログの書き方にそろえる）

## 観測記録に数量の列を足す

観測記録の `QUANTITY`（数量、`Integer`、2026-11-24 に追加）は、プラグインを新しくして `create_tables.py` をもう一度実行すると `TBL_OBSERVATION` に足される（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_OBSERVATION` に「フィールドの追加」で名前 `QUANTITY`・エイリアス「数量」・型「Long（長整数）」・NULL を許可。

- **前からある記録は空のままでよい**（空は 1 として扱う。埋める SQL は要らない）。プラグインが入れるのは、数量 2 以上の記録だけ（1 つずつの記録・消失・不可は空）
- 列を足すまで、プラグインのフォームに「数量」は出ない（点検は「注意」）。足したら、開いている人は画像を替えるか「最新を取得」で出る
- ダッシュボードのビュー（`tools/arcgis/dashboard_views_oracle.sql`）は `QUANTITY` を読むので、列を足してからビューを作り直す（[ダッシュボード](arcgis-dashboards.md)）
- 台数・隻数を ArcGIS 側で数えるときは、件数（`COUNT(*)`）でなく `SUM(NVL(QUANTITY, 1))`（消失・不可の記録は除く）。ビュー `VW_OBS_RECORD.QUANTITY` は消失・不可を 0 にしてあるので、そのまま合計すればよい

## 観測記録に建物 ID の列を足す

観測記録の `BUILDING_ID`（建物台帳の建物 ID、`Text` 64、2026-11-29 に追加）は、プラグインを新しくして `create_tables.py` をもう一度実行すると `TBL_OBSERVATION` に足され、索引も作られる（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_OBSERVATION` に「フィールドの追加」で名前 `BUILDING_ID`・エイリアス「建物ID」・型「Text」・長さ 64・NULL を許可し、属性インデックスを付ける。

- 前からある記録は空のままでよい（建物の外の記録と同じ）。プラグインはフォームで記録・直したときに入れる
- 列を足すまで、フォームに「建物」は出ず、ドック「建物」のタブ「観測記録」も出ない
- 建物ごとの記録を ArcGIS 側で数えるときは `TBL_OBSERVATION.BUILDING_ID = TBL_BUILDING.BUILDING_ID` で結ぶ（削除済み `DELETED_AT IS NOT NULL` は除く）

## 観測記録に AI の出どころの列を足す

AI の結果から取り込んだ記録の出どころ（2026-11-27 に追加）は、備考でなく列に入る。`TBL_OBSERVATION` に `SOURCE`・`AI_LAYER`・`AI_RESULT_ID`・`AI_SCORE`・`AI_MODEL`・`AI_DETECTED_AT`・`AI_CONTINUATION`、`TBL_OBSERVATION_AREA` に `SOURCE` から `AI_DETECTED_AT` まで（型は[テーブル定義](admin/esri-tables.md#tbl_observation観測記録)）。プラグインを新しくして `create_tables.py` をもう一度実行すると足される（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。

- 列を足すまで、AI の結果の記録と誤検出は止まる（「列 … を追加」と出る［E704］）。人の記録・不可範囲はそのまま保存できる
- 備考は人の欄になり、プラグインは AI の印（`[AI:…]`・`[自動継続]` など）を書かず、読まない。**前からある AI の記録**は、印を列へ移さないと「取り込み済み」「誤検出」にならず（同じ結果をもう一度取り込める）、誤検出の範囲も AI 学習で必ず背景にする範囲として扱われない。移すときは下の SQL（Oracle。ほかの DBMS は正規表現の関数を読み替える）を一度流す
- ダッシュボードのビュー `VW_OBS_RECORD` は `SOURCE` などを読むので、列を足してからビューを作り直す（[ダッシュボード](arcgis-dashboards.md)）

```sql
-- 観測記録: 印 [AI:〈レイヤー〉#〈ID〉] の 1 つ目を出どころに。継続の判定も
UPDATE TBL_OBSERVATION SET
    SOURCE = CASE WHEN NOTE LIKE '外部AI %' THEN '外部AI' ELSE 'AI検出' END,
    AI_LAYER = REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 1, NULL, 1),
    AI_RESULT_ID = REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 1, NULL, 2),
    AI_CONTINUATION = REGEXP_SUBSTR(NOTE, '\[(自動継続[^]]*|選択継続)\]', 1, 1, NULL, 1)
WHERE SOURCE IS NULL AND REGEXP_LIKE(NOTE, '\[AI:[^]#]*#[^]]*\]');

-- プラグイン内の検出（印が [AI:検出@〈ミリ秒〉#〈地物ID〉]）: 検出日時を入れ、転記先の印もあればそちらを出どころに
UPDATE TBL_OBSERVATION SET
    AI_DETECTED_AT = DATE '1970-01-01' + TO_NUMBER(REGEXP_SUBSTR(AI_LAYER, '^検出@(-?[0-9]+)$', 1, 1, NULL, 1)) / 86400000,
    AI_LAYER = NVL(REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 2, NULL, 1), '（検出レイヤー）'),
    AI_RESULT_ID = NVL(REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 2, NULL, 2), AI_RESULT_ID)
WHERE AI_LAYER LIKE '検出@%';

-- 不可範囲・誤検出の表: 誤検出（備考が「AI誤検出:」で始まり印があるもの）
UPDATE TBL_OBSERVATION_AREA SET
    SOURCE = 'AI誤検出',
    AI_LAYER = REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 1, NULL, 1),
    AI_RESULT_ID = REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 1, NULL, 2)
WHERE SOURCE IS NULL AND NOTE LIKE 'AI誤検出%' AND REGEXP_LIKE(NOTE, '\[AI:[^]#]*#[^]]*\]');

UPDATE TBL_OBSERVATION_AREA SET
    AI_DETECTED_AT = DATE '1970-01-01' + TO_NUMBER(REGEXP_SUBSTR(AI_LAYER, '^検出@(-?[0-9]+)$', 1, 1, NULL, 1)) / 86400000,
    AI_LAYER = NVL(REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 2, NULL, 1), '（検出レイヤー）'),
    AI_RESULT_ID = NVL(REGEXP_SUBSTR(NOTE, '\[AI:([^]#]*)#([^]]*)\]', 1, 2, NULL, 2), AI_RESULT_ID)
WHERE AI_LAYER LIKE '検出@%';

-- （任意）備考から印を消す。「AI検出: ship 0.87 …」の説明は残る
UPDATE TBL_OBSERVATION SET NOTE = TRIM(REGEXP_REPLACE(NOTE, '\s*\[(AI:[^]]*|自動継続[^]]*|選択継続)\]', ''))
WHERE SOURCE IS NOT NULL;
UPDATE TBL_OBSERVATION_AREA SET NOTE = TRIM(REGEXP_REPLACE(NOTE, '\s*\[AI:[^]]*\]', ''))
WHERE SOURCE = 'AI誤検出';
COMMIT;
```

確信度・モデルは前からある記録では空のまま（備考の説明文から確実には読み取れないため）。編集の記録（エディター トラッキング・監査ログ）を残している層では、この SQL の更新は記録されない。

## 分類 ID・個体 ID の列を足す

分類の ID（2026-12-01 に追加）。分類の名前を変えても・場所を移しても変わらない ID を分類に持たせ、観測記録がその ID で分類につながる（[観測記録](features/observations.md#分類-id分類と記録のつながり)）。`TBL_TAXONOMY` に `CLASS_ID`、`TBL_OBSERVATION` に `CLASS_ID` と `MEMBER_ID`（どれも `Text` 64、NULL を許可、属性インデックス付き。型は[テーブル定義](admin/esri-tables.md#tbl_observation観測記録)）。プラグインを新しくして `create_tables.py` をもう一度実行すると足され、索引も作られる（参照で公開しているなら、サービスを止めてから実行し、続けて `publish_service.py publish` で上書き公開）。

- 列を足すまでは前と同じ動き（分類 ID は使わない）。`TBL_TAXONOMY` に列があるときだけ、記録に ID を入れる
- 列を足しただけでは、前からある分類・記録の ID は空のまま。下のツールか、プラグインの「分類体系の編集」→「その他」→「記録の種別を統一…」で入れる（入る値はどちらも同じ）
- ダッシュボード・SQL で分類と記録を結ぶときは `TBL_OBSERVATION.CLASS_ID = TBL_TAXONOMY.CLASS_ID`、個体は `TBL_OBSERVATION.MEMBER_ID = TBL_TAXONOMY_MEMBER.MEMBER_ID`

### 既存の記録に分類 ID を入れる

`tools/arcgis/class_ids.py`（ArcGIS Pro の Python。MIKAGE のフォルダーの `tools/arcgis` から実行する。プラグインの分類の扱い `mikage/core/obs` を読むので、フォルダーごとそろえておく）。まず `--dry-run` で件数を見る:

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" class_ids.py ^
    --workspace C:\gis\connections\mikage_owner.sde --dry-run
```

1. `TBL_TAXONOMY` の `CLASS_ID` が空の分類に ID を入れる（パスから決まる UUID。プラグインが同じ分類に付ける値と同じ）
2. `TBL_OBSERVATION` の記録に、種別の分類の `CLASS_ID` と、対象物の名前が既知の個体（`TBL_TAXONOMY_MEMBER`）の名前か別名と同じときその `MEMBER_ID` を入れる（種別の分類とその上下の個体で 1 つに決まるときだけ）
3. 古い名前のままで `CLASS_ID` のある記録の種別を、その分類の今の名前にする
4. 分類体系にない種別（自由に書いた種別など）を件数つきで出す（そのまま。分類を足すか、記録の種別を直す）

- 何度実行してもよい（2 回目からは足りないものだけ）。修正日時（`UPDATED_AT`）・更新者は変えない。対象物の名前は書き換えない
- 属性名は既定の名前で読む（設定ファイルの `fields` で名前を変えたテーブルには、プラグインの「記録の種別を統一…」を使う）。表の名前は `--taxonomy`・`--members`・`--observations` で変えられる
- 編集の記録（エディター トラッキング）を付けた層では、このツールの更新も記録される

## 諸元の項目の列を足す

諸元の項目を、全体だけでなく大分類ごと・分類ごと・個体ごとに持つ（2026-12-02 に追加。tsudo「大分類ごと（もっと言えばモノごとにも）別々の諸元項目持たせられないかな」）。項目の定義（JSON）を `TBL_TAXONOMY` と `TBL_TAXONOMY_MEMBER` の `SPEC_FIELDS`（`String(4000)`、NULL を許可）に持つ（型は[テーブル定義](admin/esri-tables.md#tbl_taxonomy分類体系)）。

本番の移行の手順:

1. ArcGIS Server のサービスを止める（参照で公開しているとき。属性を足す間、表がロックされるため）
2. プラグインを新しくして `create_tables.py` をもう一度実行する（2 つの表に `SPEC_FIELDS` が足される。ほかの表・属性・データはそのまま）
3. `publish_service.py publish` で上書き公開し、サービスを動かす
4. 利用者のプラグインを新しくする

- データの移行はない。諸元の値（`SPECS`）はそのままで、全体の項目（`#諸元項目` の行）もそのまま使う
- 前の版で項目ごとに「大分類」を指定していた（`#諸元項目` の行の `roots`）ときは、その指定は読まなくなる（全体の項目になる）。その大分類を選んで「諸元」タブの「項目の追加・整理…」で付け直し、「全体の諸元の項目…」で全体から外す
- 列を足すまでは前と同じ（全体の項目だけ）。分類・個体の「項目の追加・整理…」は開けるが、列がないことが出て保存できない
- 設定ファイルで属性名を変えているときは `taxonomyTable.fields.fields`・`taxonomyTable.members.fields.fields`（既定 `SPEC_FIELDS`）

## 全長の列を足す

分類体系の諸元の「全長」を、独立した数値の列 `LENGTH_M`（`Double`、NULL を許可）にも持つ（2026-12-02 に追加。tsudo「諸元の長さだけは独立した列にしてもいいかも」）。`TBL_TAXONOMY` と `TBL_TAXONOMY_MEMBER` に足す（型は[テーブル定義](admin/esri-tables.md#tbl_taxonomy分類体系)）。プラグインを新しくして `create_tables.py` をもう一度実行すると足される（参照で公開しているなら、サービスを止めてから実行し、続けて `publish_service.py publish` で上書き公開）。

- 列を足すまでは前と同じ（全長は `SPECS` の中だけ）。観測記録の「長さからの候補」は列がなくても `SPECS` の全長で出る
- プラグインは分類体系を保存したとき、変えた分類・個体の `LENGTH_M` を `SPECS` と一緒に書く。読むときは `LENGTH_M` が正（ArcGIS Pro や SQL で直した値が効く）
- 前からある行は下のツールで入れる。分類体系をまとめて取り込むときは、諸元の全長の列（`全長（m）` など）がそのまま `LENGTH_M` にも入る
- ダッシュボード・SQL では `TBL_TAXONOMY.LENGTH_M` で長さを検索・集計できる（`SPECS` の JSON を読まなくてよい）

### 既存の分類に全長を入れる

`tools/arcgis/spec_lengths.py`（ArcGIS Pro の Python。MIKAGE のフォルダーの `tools/arcgis` から実行する）。まず `--dry-run` で件数を見る:

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" spec_lengths.py ^
    --workspace C:\gis\connections\mikage_owner.sde --dry-run
```

1. `TBL_TAXONOMY`・`TBL_TAXONOMY_MEMBER` の `LENGTH_M` が空の行に、`SPECS` の「全長」の数値を入れる（「約 248 m」は 248）
2. 数値の読めない全長（「不明」など）と、`LENGTH_M` と `SPECS` の全長が違う行を件数で出す（そのまま）

- 何度実行してもよい（2 回目からは足りないものだけ）。`SPECS`・修正日時は変えない
- 表の名前は `--taxonomy`・`--members` で変えられる（属性名は既定の名前で読む）

## 上の分類名も表示する階層の列を足す

分類の階層ごとに、上の分類の名前を付けて表示できるようにする（「改良型(個体名)」→「〇〇級 改良型(個体名)」。2026-12-26。[観測記録](features/observations.md#上の分類名も表示)）。`TBL_TAXONOMY` に `PARENT_NAME_LEVELS`（`String(1000)`、NULL を許可。型は[テーブル定義](admin/esri-tables.md#tbl_taxonomy分類体系)）を足す。

[2026-12-25 の変更](#2026-12-25-の変更をまとめて入れる識別符号衛星とモードの紐付け地上局)をまだ入れていなければ、その手順の `create_tables.py` でこの列も一緒に足されるので、下の作業は要らない。

1. 参照で公開しているなら、`MIKAGE` サービスを止める（属性を足す間、表がロックされるため）
2. プラグインを新しくして `create_tables.py` をもう一度実行する（`PARENT_NAME_LEVELS` が足される。ほかの表・属性・データはそのまま）
3. `publish_service.py publish` で上書き公開し、サービスを起動する
4. 「分類体系の編集」で大分類を選び、「上の分類名も表示」で階層を選んで「変更」

- 列がなくてもプラグインは動く（分類名だけの表示のまま。「上の分類名も表示」は選べず、列がないことが出る）。設定ファイルは変えなくてよい（属性名を変えているときは `taxonomyTable.fields.parentNameLevels`）
- 前からある観測記録は書き換えない（表示のときに種別のパスから上の分類名を取り出す）。前の版の MIKAGE は分類名だけの表示のまま

## 観測記録に可動部の表を足す

可動部（2026-12-01 に追加し、同日に作り直し）。分類ごとの平面図で選んだ部品（ハッチ・ドア・クレーンのブームなど）の状態（開・閉など）・角度（回る部品）・数値（仰角など）を、記録とは別の表 `TBL_OBS_PART`（1 記録の 1 可動部 1 行、形なしのテーブル）に持つ（[観測記録](features/observations.md#可動部ハッチブームなど)）。平面図と部品の定義は `TBL_TAXONOMY` の `PART_PLAN`。プラグインを新しくして `create_tables.py` をもう一度実行すると、`TBL_OBS_PART`（テーブル、属性インデックス付き）が作られ `TBL_TAXONOMY` に `PART_PLAN` が足される（型は[テーブル定義](admin/esri-tables.md#tbl_obs_part観測記録の可動部)）。続けて `publish_service.py publish` で上書き公開し、設定ファイルの `observationStores[]` に `"parts": "…/FeatureServer/<TBL_OBS_PART の番号>"` を足す（`publish_service.py config` で作り直してもよい）。

- `parts` を書くまで、フォームに可動部の欄は出ない（分類体系に平面図を作っても記録しない）。ローカルの GeoPackage は表を足さなくても持つ
- `TBL_TAXONOMY` に `PART_PLAN` がないと、分類体系の編集で平面図を作っても保存されない（分類のドックに「共有の分類テーブルに PART_PLAN がない」と出る。設定ファイルの `taxonomy` の `plan` は読む）
- 前からある記録には行がない（「記録なし」）。埋める必要はない
- 最初の版（2026-12-01 の、ラインで `DIRECTION`・`LENGTH_M` を持つ `TBL_OBS_PART`、`TBL_TAXONOMY` の `PARTS`）を作っていたときは、その記録は引き継がない（tsudo「先に作った記録は後方互換は不要」）。`TBL_OBS_PART` を消してから `create_tables.py` を実行し直すと形なしの表で作り直される（消さなくても読み書きはできる。形は書かず、`PART_ANGLE` は足される）。`TBL_TAXONOMY` の `PARTS` は使わないので消してよい
- 記録の種別・撮像日時と合わせるときは `OBS_ID` で結ぶ（ダッシュボード用のビュー `VW_OBS_PART` は[ダッシュボード](arcgis-dashboards.md#o4-可動部の状態)）:

```sql
SELECT o.OBS_ID, o.OBJECT_ID, o.OBJECT_NAME, o.KIND, o.CLASS_ID, o.IMAGE_TIME,
       p.PART_ID, p.PART_NAME, p.PART_STATE, p.PART_ANGLE, p.PART_VALUE, p.PART_POS
  FROM TBL_OBSERVATION o JOIN TBL_OBS_PART p ON p.OBS_ID = o.OBS_ID
 WHERE o.DELETED_AT IS NULL
```

### 移動部品の位置の列を足す

2026-12-23 に追加した[移動部品](features/observations.md#移動部品レール上の位置)（レールの上を動く門型クレーン・移動屋根など）の位置を、`TBL_OBS_PART` の `PART_POS`（Double、レールの端から 0〜100%）に持つ。前からある表には次の手順で足す（データはそのまま）。

1. ArcGIS Server のサービスを止める（参照で公開しているとき。属性を足す間、表がロックされるため）
2. プラグインを新しくして `create_tables.py` をもう一度実行する（足りない列だけが足される）
3. `publish_service.py publish` で上書き公開し、サービスを動かす。設定ファイルは変えなくてよい（`parts` の `fields` を書いているときは `"pos": "PART_POS"` を足す）
4. ダッシュボード用のビューを使っているときは、`VW_OBS_PART` を作り直して登録し直す（`PART_POS`・`POS_LABEL`・`PREV_POS`・`MOVE_PCT` の 4 列が増える。登録の情報は流し直すだけでは変わらない）。ダッシュボード用のサービスを止め、ArcGIS Pro で `VW_OBS_PART` を削除し、`dashboard_views_oracle.sql` を流し、`GRANT SELECT` を付け直して「ジオデータベースに登録」し、Web レイヤーを上書きする（[ビューの作り直し](arcgis-dashboards.md#本番での適用手順ビューの作り直し)の `VW_OBS_PART` だけの版）。`PART_POS` を足したあとに流す

[個体の平面図の列](#個体の平面図の列を足す)も同じ日に足したので、まだどちらも足していなければ、`create_tables.py`・上書き公開・ビューの作り直しは 1 回で両方が済む。

列を足すまでは、移動部品の位置だけが保存されない（記録とほかの可動部は保存し、「移動部品の位置は保存不可」と出す）。平面図は `TBL_TAXONOMY` の `PART_PLAN` に入るので、列は増えない。

## 個体の平面図の列を足す

既知の個体が、分類とは別に自分の可動部の平面図を持てるようにする（2026-12-23。[観測記録](features/observations.md#可動部ハッチブームなど)）。`TBL_TAXONOMY_MEMBER` に `PART_PLAN`（`String(4000)`、NULL を許可。型は[テーブル定義](admin/esri-tables.md#tbl_taxonomy_member分類の既知の個体)）を足す。

1. 参照で公開しているなら、`MIKAGE` サービスを止める
2. プラグインを新しくして `create_tables.py` をもう一度実行する（`PART_PLAN` が足される。ほかの表・属性・データはそのまま）
3. `publish_service.py publish` で上書き公開し、サービスを起動する
4. ダッシュボード用のビューを使っているなら、`dashboard_views_oracle.sql` の `VW_OBS_PART` を流し直す（`STATE_COLOR` が個体の平面図の色を先に見る。この変更だけなら列は変わらず、登録・公開のやり直しは要らない。[移動部品の位置の列](#移動部品の位置の列を足す)をまだ足していなければ、ビューの列が増えるので、そちらの手順 4 のとおりに登録し直す）。`VW_OBS_PART` は `TBL_TAXONOMY_MEMBER` の `PART_PLAN` を読むので、手順 2 のあとに流す

- 列がなくてもプラグインは動く（個体の平面図だけが保存されず、個体の「可動部」タブにそう出る）。設定ファイルは変えなくてよい（属性名を変えているときは `taxonomyTable.members.fields.plan`）
- ローカルの GeoPackage は個体の情報（`MEMBER_INFO`）の中に持つので、足す列はない

## 観測記録の確認の流れを入れる

観測記録の品質保証（2026-12-05 に追加。tsudo「データガバナンスの確立に向けた品質保証の機能（特に観測結果）」）。`TBL_OBSERVATION` に判読の種別 `READ_KIND` と確認の状態 `REVIEW_STATE`、確認の記録の表 `TBL_OBS_REVIEW`（形なしのテーブル）を足す（[判読と同定](features/observations.md#判読と同定あとから分かった種別)・[確認の流れ](features/observations.md#確認の流れ)。型は[テーブル定義](admin/esri-tables.md#tbl_obs_review観測記録の確認)）。

本番の移行の手順:

1. ArcGIS Server のサービスを止める（参照で公開しているとき。属性を足す間、表がロックされるため）
2. プラグインを新しくして `create_tables.py` をもう一度実行する（2 つの列と `TBL_OBS_REVIEW`、索引が足される。ほかの表・属性・データはそのまま）
3. 下の `obs_quality_migrate.py` で、前からある記録を確認済みにし、判読の種別と同定を入れる
4. `publish_service.py publish` で上書き公開し、サービスを動かす。設定ファイルの `observationStores[]` に `"reviews": "…/FeatureServer/<TBL_OBS_REVIEW の番号>"` を足す（`publish_service.py config` で作り直してもよい）
5. 利用者のプラグインを新しくする（確認するのは担当「観測記録の担当」の人。確認だけの担当はない。[担当](features/screen.md#担当と使える機能rolegroups)）

- `reviews` を書くまでは前と同じ（確認の流れは使わない。判読の種別は列があれば入る）
- 3 を飛ばしても動く（状態が空の記録は確認済み、判読の種別が空の記録は種別と同じとみなす）。ダッシュボード・SQL・ほかのシステムから見て値をそろえるために入れる
- 二重確認はチームごと（2026-12-07 から）: `create_tables.py` をもう一度実行するとチームの表 `TBL_REQUEST_GROUP` に `DOUBLE_CHECK` が足される。足すまでは全員の記録を確認待ちにし、足したあとは二重確認をオンにしたチーム（とその下のチーム）の人の記録だけを確認待ちにする（ほかは完了でそのまま確認済み）。オンにするのは撮像計画の担当（「撮像依頼 ▸ チーム…」）。[だれの記録を確認に回すか](features/observations.md#だれの記録を確認に回すかチームの二重確認)

### 既存の記録を確認済みにする

`tools/arcgis/obs_quality_migrate.py`（ArcGIS Pro の Python。MIKAGE のフォルダーの `tools/arcgis` から実行する。同定は同じフォルダーの `class_ids.py` を使うので、フォルダーごとそろえておく。tsudo 2026-12-05「過去データはいったんすべて確認済みの状態にしたい 同定も埋めるように」）。まず `--dry-run` で件数を見る:

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" obs_quality_migrate.py ^
    --workspace C:\gis\connections\mikage_owner.sde --dry-run
```

1. `TBL_OBSERVATION` の確認の状態（`REVIEW_STATE`）が空の記録を「確認済み」にする（消した記録も）
2. 判読の種別（`READ_KIND`）が空の記録に、種別（`KIND`）を入れる（前の記録は判読と同定が同じ値だったため）。種別も空の記録は件数を出してそのまま
3. 同定の分類 ID・個体 ID（`CLASS_ID`・`MEMBER_ID`）を入れる（`class_ids.py` と同じ。[既存の記録に分類 ID を入れる](#既存の記録に分類-id-を入れる)）。分類体系の表か `CLASS_ID` がなければ飛ばす（`--no-class-ids` で飛ばす）
4. 作業中・確認待ち・差し戻しの記録（新しいプラグインで記録したもの）は件数を出してそのまま。`--all-states` を付けると、それも確認済みにし、`TBL_OBS_REVIEW` の確認待ち・確認中・差し戻しの確認を確認済みにする（完了日時は実行した時、メモに「移行で確認済み」）

- 何度実行してもよい（2 回目からは足りないものだけ）。修正日時（`UPDATED_AT`）・更新者・種別は変えない（修正日時を変えると、通報の記録で「通報後に訂正あり」になり、訂正としてもう一度抽出される）
- `create_tables.py` で列を足す前に実行すると「`READ_KIND`・`REVIEW_STATE` がない」で止まる
- 属性名は既定の名前で読む。表の名前は `--observations`・`--reviews` で変えられる
- 編集の記録（エディター トラッキング）を付けた層では、このツールの更新も記録される

## ダッシュボードのコメントと変更履歴の表を足す

統合データ分析のダッシュボードの「コメント」と「履歴」（2026-12-23 に追加。[ダッシュボード](features/analysis.md#ダッシュボード)）に、`TBL_DASHBOARD_COMMENT` と `TBL_DASHBOARD_REVISION`（形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_dashboard_commentダッシュボードのコメント)）を足す。

1. 参照で公開しているなら、`MIKAGE` サービスを止める
2. プラグインを新しくして `create_tables.py` をもう一度実行する（2 つの表と索引が足される。ほかの表・属性・データはそのまま）
3. `publish_service.py publish` で上書き公開し、サービスを起動する
4. 設定ファイルに 2 行足す（番号は公開したサービスのもの。`publish_service.py config` で作り直してもよい）: `"dashboardComments": "…/FeatureServer/60"`、`"dashboardRevisions": "…/FeatureServer/61"`

- 書くまでは前と同じ（「コメント」「履歴」のボタンが出ない）。片方だけでもよい
- 変更履歴に残るのは、足したあとの保存から（最初の保存では、その前の版も残る）

## ダッシュボードの共有の列を足す

統合データ分析のダッシュボードをチームや人と共有する（2026-12-23 に追加。[ダッシュボード](features/analysis.md#ダッシュボード)の「チームでの共有」）には、`TBL_DASHBOARD` に `SHARED_WITH`（共有の相手、`Text` 4000）を足す。プラグインを新しくして `create_tables.py` をもう一度実行すると足される（参照で公開しているなら、先にサービスを止め、続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_DASHBOARD` に「フィールドの追加」で名前 `SHARED_WITH`・エイリアス「共有の相手」・型「Text」・長さ 4000・NULL を許可。設定ファイルは変えない。

- 前からあるダッシュボードは空のままでよい（作成者だけが変更できる。前と同じ）
- 列を足すまで、「共有…」の窓に相手を選ぶ欄は出ない

## ダッシュボードの「承認してから公開」の列を足す

確認用で編集し、ほかの「編集できる」人が承認してから全員に反映する（2026-12-23 に追加。[ダッシュボード](features/analysis.md#ダッシュボード)の「承認してから公開」）には、次の列を足す。プラグインを新しくして `create_tables.py` をもう一度実行すると足される（参照で公開しているなら、先にサービスを止め、続けて `publish_service.py publish` で上書き公開）。上の `SHARED_WITH` も要る。型と中身は[テーブル定義](admin/esri-tables.md#tbl_dashboardダッシュボード)。

- `TBL_DASHBOARD`: `PUBLISH_MODE`・`ASKED_BY`・`ASKED_AT`・`RETURNED_BY`・`RETURNED_AT`・`REVIEW_NOTE`（6 列とも足すまで、「公開の仕方」は選べない）
- `TBL_DASHBOARD_REVISION`: `APPROVED_BY`（なくても公開できる。だれが承認したかが履歴に残らないだけ）
- 前からあるダッシュボードは空のままでよい（保存したらすぐ反映。前と同じ）

## ダッシュボードの共通の指標の表を足す

統合データ分析のダッシュボードの「共通の指標」（2026-12-23 に追加。[ダッシュボード](features/analysis.md#ダッシュボード)）に、`TBL_DASHBOARD_METRIC`（形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_dashboard_metricダッシュボードの共通の指標)）を足す。

1. 参照で公開しているなら、`MIKAGE` サービスを止める
2. プラグインを新しくして `create_tables.py` をもう一度実行する（表 1 つと索引が足される。ほかの表・属性・データはそのまま）
3. `publish_service.py publish` で上書き公開し、サービスを起動する
4. 設定ファイルに 1 行足す（番号は公開したサービスのもの。`publish_service.py config` で作り直してもよい）: `"dashboardMetrics": "…/FeatureServer/62"`
5. 担当「管理者」を選んだ人が、ダッシュボードの一覧の「共通の指標」を開いて「はじめの指標を登録」を押す（撮像率・判読済みの割合・「可」の割合・平均の可視率・合格の割合。1 回だけ）

- 書くまでは前と同じ（「共通の指標」のボタンが出ない）
- 使うのは全員、足す・変える・廃止は担当「管理者」を選んだ人だけ

## ダッシュボードの編集中の人の表を足す

ダッシュボードの編集中に「suzuki も編集中」と出す表 `TBL_DASHBOARD_EDITING`（2026-12-23 に追加。形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_dashboard_editingダッシュボードの編集中の人)）を足す。手順は上の「コメントと変更履歴の表を足す」と同じ（いっしょに足せば `create_tables.py` と公開は 1 度でよい）で、設定ファイルに足すのは 1 行: `"dashboardEditing": "…/FeatureServer/63"`

- 書かなくても、2 人の編集を保存のときに合わせることと、編集中にほかの人が保存した知らせは使える

## チケット管理の表を足す

[チケット管理](features/tickets.md)（2026-12-27 に追加）の表 10 個（`TBL_TICKET_PROJECT`・`TBL_TICKET_OPTION`・`TBL_TICKET`・`TBL_TICKET_COMMENT`・`TBL_TICKET_CHANGE`・`TBL_TICKET_LINK`・`TBL_TICKET_WATCH`・`TBL_TICKET_WORK`・`TBL_TICKET_PLAN`・`TBL_TICKET_SETTING`。どれも形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_ticketチケット)）を足す。今ある表への列の追加はない。

1. プラグインを新しくして `create_tables.py`、続けて `assign_ids.py`（番号 `TKT-000001` のシーケンスと属性ルール）を実行し、`publish_service.py publish` で上書き公開する
2. 設定ファイルに `tickets` を足す（`create_tables.py` と `publish_service.py` が出す設定例のとおり。10 個そろわないと使えない）
3. 統合データ分析のタブ「チケット」で、不具合・要望を受けるプロジェクトを作り（テンプレートは「開発管理」）、プロジェクトの設定の「プロジェクト ID」をコピーして、設定ファイルの `tickets` に `"feedbackProject": "TP-…"` を足す。全員に「不具合・要望の連絡」ドックが出る

- 添付ファイルは `TBL_TICKET` の ArcGIS の添付に入る（`create_tables.py` が有効にする）。有効でないサービスでは、添付の欄だけが出ない
- `assign_ids.py` の前でも使える（番号は MIKAGE が次の番号を振る）。続けて同時に作ると同じ番号が 2 つできることがあるので、番号のルールは早めに入れる
- 止めるときは、設定ファイルから `tickets` を消す。タブもドックも出なくなり、表の行は残る

## 汎用通知の表を足す

起票などを人・チーム・開発者グループに知らせる[汎用通知](features/tickets.md#汎用通知notices)（2026-12-28 に追加）の表 `TBL_NOTICE`（形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_notice通知)）と、`TBL_USERS` の `EMAIL`・`NOTICE_READ_AT` の 2 列を足す。

1. プラグインを新しくして `create_tables.py` を実行し、`publish_service.py publish` で上書き公開する（レイヤー 78。チケット管理の表といっしょに足せば 1 度でよい。`assign_ids.py` は要らない）
2. 設定ファイルに 1 行足す: `"notices": "…/FeatureServer/78"`

- 書くまでは前と同じ。設定に書いて表がまだないときも、起票は保存できて、前からの通知は届く（起票した人に「通知だけ書き込みに失敗」と出る）
- 30 日より古い行は `scheduled_tickets.py`（[チケットの定期処理](features/tickets.md#定期処理タスクスケジューラ)）が消す。登録していなければ行が残るだけで、画面には 30 日分しか出ない
- メールでも知らせるときは、設定ファイルに `notices.mail` を足す（[通知のメール](features/tickets.md#通知のメールnoticesmail)。表の作業は要らない）
- 止めるときは、設定ファイルから `notices` を消す。表の行は残る

## ナレッジの表を足す

[ナレッジ](features/knowledge.md)（2026-12-30 に追加）の表 4 個（`TBL_KNOWLEDGE`・`TBL_KNOWLEDGE_LINK`・`TBL_KNOWLEDGE_FIGURE`・`TBL_KNOWLEDGE_REVISION`。どれも形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_knowledgeナレッジの記事)）を足す。今ある表への列の追加はない。

1. プラグインを新しくして `create_tables.py` を実行し、`publish_service.py publish` で上書き公開する（レイヤー 79〜82。`assign_ids.py` は要らない）
2. 設定ファイルに `knowledge` を足す（`create_tables.py` と `publish_service.py` が出す設定例のとおり。4 個そろわないと使えない）
3. 統合データ分析のタブ「ナレッジ」で記事を 1 つ書き、写真を貼り付けて保存する。写真が入れば完了

- 写真は `TBL_KNOWLEDGE_FIGURE` の ArcGIS の添付に入る（`create_tables.py` が有効にする）。有効でないサービスでは、写真の欄だけが出ない
- 分類のルールと運用のルールを承認するのは、記事の管理人と、担当「管理者」の人
- 分類とのつながりは分類の `CLASS_ID` を使う。`CLASS_ID` のない分類の表なら、先に[分類 ID](admin/esri-tables.md#tbl_taxonomy分類体系) を付ける
- 止めるときは、設定ファイルから `knowledge` を消す。タブもボタンも出なくなり、表の行は残る

## データの変更の記録の表を足す

[データ管理](features/data-management.md)（分類の統合など。2026-12-30 に追加）の表 2 個（`TBL_DATA_CHANGE`・`TBL_DATA_CHANGE_ITEM`。どちらも形なしのテーブル。型は[テーブル定義](admin/esri-tables.md#tbl_data_changeデータの変更の記録)）を足す。今ある表への列の追加はない。

1. プラグインを新しくして `create_tables.py` を実行し、`publish_service.py publish` で上書き公開する（レイヤー 83・84。`assign_ids.py` は要らない）
2. 設定ファイルに `dataChanges` を足す（`create_tables.py` と `publish_service.py` が出す設定例のとおり。2 個そろわないと使えない）
3. 担当「管理者」の人が統合データ分析を開く。メニューに「データ管理」が出れば完了

- 分類の統合は、観測記録・分類体系・個体の表に書く。どれも編集できるサービスであること（観測記録を書けているなら足りている）
- `TBL_ALERT_RULE`・`TBL_REFERENCE_INFO`・`TBL_GLOSSARY`・練習の表も、編集できれば分類の名前を書き換える。読み取りだけで公開しているなら、そのままでよい（前の名前を今の分類として読む）
- 入れる前に変えた分類の名前は、読み替えの対象にならない
- 止めるときは、設定ファイルから `dataChanges` を消す。「データ管理」が出なくなり、前の名前の読み替えも止まる。表の行は残る

## 候補の種別の列を足す

観測記録の `KIND_CANDIDATES`（候補の種別、`Text` 2000、2026-12-10 に追加。[候補の種別](features/observations.md#候補の種別a-か-b-か分からないとき)）は、プラグインを新しくして `create_tables.py` をもう一度実行すると `TBL_OBSERVATION` に足される（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_OBSERVATION` に「フィールドの追加」で名前 `KIND_CANDIDATES`・エイリアス「候補の種別」・型「Text」・長さ 2000・NULL を許可。

- 前からある記録は空のままでよい（1 つの種別で判読した記録と同じ）
- 列を足すまで、フォームに「候補」とその行は出ない。足したら、開いている人は画像を替えるか「最新を取得」で出る
- ダッシュボードのビュー `VW_OBS_RECORD` が読むので、列を足してからビューを作り直し、新しいビュー `VW_OBS_CANDIDATE` を作る（[ダッシュボード](arcgis-dashboards.md#候補の種別)）
- 中身は JSON の配列（`[{"kind": "…", "classId": "…", "member": "…", "memberId": "…"}]`）。ArcGIS 側で候補ごとに数えるときは `VW_OBS_CANDIDATE`（Oracle の `JSON_TABLE` で開いてある）を使う

## 衛星名の対応表に種別の列を足す

`TBL_SATELLITE_ALIAS` の `SENSOR_TYPE`（種別、`Text` 64、2026-12-25 に追加）は、[光学と IR の両方を積む衛星](features/plan.md#光学と-ir-の両方を積む衛星)の画像を、画像カタログでの名前ごとに光学か IR かに分ける列。

1. プラグインを新しくして `create_tables.py` をもう一度実行する（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_SATELLITE_ALIAS` に「フィールドの追加」で名前 `SENSOR_TYPE`・エイリアス「種別」・型「Text」・長さ 64・NULL を許可
2. 設定ファイルの `satelliteAliases` の `fields` に `"kind": "SENSOR_TYPE"` を足す
3. `tools/satellite_editor.html` で、その衛星の別名ごとに種別を入れる

- 前からある行は空のままでよい（衛星カタログの種別と同じ）。両方を積む衛星がなければ、足さなくてよい
- 日次の計算の Web ツールを使っているなら、新しい版で[公開し直す](daily-webtool.md)

## 2026-12-25 の変更をまとめて入れる（識別符号・衛星とモードの紐付け・地上局）

同じ日に入った 3 つは、データベースの作業を 1 回で済ませられる。くわしくはそれぞれの節: [識別符号を付ける](#識別符号を付ける)・[衛星とモードの紐付けの表を足す](#衛星とモードの紐付けの表を足す)・[地上局・処理の工程の表を足す](#地上局処理の工程の表を足す)。

1. 全員の MIKAGE を新しい版にする（前の版は ID を書かないので、先に）。zip は `build_zip.py --version 0.4.0.20261228090000` のように版を付けて作る（付けないといつも `0.4.0` で、だれが新しい版にしたかも、8. の Web ツールとの版の違いも分からない。`make_plugin_repo.py` は自動で付ける）
2. ArcGIS Server のサービスを止める（参照で公開しているとき）
3. `create_tables.py`: 番号の列・名前の横の ID の列・表 4 つ（レイヤー番号 64〜67）が足される（あとで入った[上の分類名も表示する階層の列](#上の分類名も表示する階層の列を足す)も一緒に）。公開に使うユーザーがデータ所有者と違うなら、`--grant-edit 〈そのユーザー〉` を付ける（新しい表には、付けるまで所有者のほかに権限がない）
4. `assign_ids.py --dry-run` で一覧を確かめ、`--dry-run` を外して実行する。3. で権限を付けたあとに実行する（表に書き込めるユーザーに、番号のシーケンスを使う権限も付ける）
5. `publish_service.py publish` で上書き公開する（`--config` に、いまの設定ファイルとは別の名前を書く）
6. ダッシュボード用のビューを使っているなら `dashboard_views_oracle.sql` を流し直す
7. 5. で書き出した設定ファイルから、次の 4 つをいまの設定ファイルに写して配る: `satelliteCatalogs` の `fields.satId`、`sensorCatalogs` の `fields.modeId`、`satelliteModes`、`groundStations`
8. [日次の計算の Web ツール](#日次の計算の-web-ツールを公開するarcgis-enterprise)を使っているなら、新しい版で公開し直す
9. `tools/satellite_editor.html` で、地上局・下ろせる地上局・処理の工程と、モードを共有したい衛星の紐付けを入れる

3.〜6. は先に試しのデータベースで通しておくとよい（グローバル ID が前からある行に付くかを、そこで確かめる）。7. と 9. は使うものだけでよく、後日でもよい。設定ファイルを zip に同梱しているなら、7. の 4 つ（レイヤー番号は 64〜67 で決まっている）を先に入れた zip を配ってもよい: 表ができるまで「接続と表の点検」に注意が出るだけで、今まで通り動く。

`groundStations` を座標の配列で書いた前の設定ファイルは、新しい版では地上局が使われない（設定の問題として出る。ほかは動く）。消しておき、7. で表の URL にする。

4. のあとは前の版の MIKAGE に戻さない（戻すなら、また新しい版にしたときに `assign_ids.py` をもう一度実行し、「名前と ID が違う行」を直す）。3. までで止めても、公開し直す前でも、新しい版は名前で判定して動く。

行の多い表（地名検索の `TBL_PLACE_NAME` など）は、グローバル ID を足すのに時間がかかることがある。急ぐ日は `create_tables.py --skip TBL_PLACE_NAME` で後日にしてよい（ほかの表からは指されない）。

開いたままの MIKAGE は列の一覧を 10 分ほど控えているので、作業の直後に書いた行には ID が入らないことがある。その行は名前で判定するのでそのまま使える。埋めるには、あとで `assign_ids.py` をもう一度実行する（空の ID だけが埋まる）。

## 衛星とモードの紐付けの表を足す

[衛星とモードの紐付け](features/plan.md#衛星とモードの紐付けsatellitemodes)（2026-12-25 に追加）は、同じモードを何機かで使うときに、モードの性能を 1 行だけで持つためのもの。使わなければ足さなくてよい（今まで通りセンサー名で決まる）。

1. プラグインを新しくして `create_tables.py` をもう一度実行する。`TBL_SATELLITE` に `SAT_ID`、`TBL_SENSOR_MODE` に `MODE_ID`（どちらも `Text` 64）と、形なしのテーブル [`TBL_SATELLITE_MODE_LINK`](admin/esri-tables.md#tbl_satellite_mode_link衛星とモードの紐付け) が足される
2. [ID を振る](#衛星とモードの-id-を振る)
3. `publish_service.py publish` で上書き公開する（新しい表のレイヤー番号は 64）
4. 設定ファイルに 3 か所足す: `"satelliteModes": "…/FeatureServer/64"`、`satelliteCatalogs` の `fields` に `"satId": "SAT_ID"`、`sensorCatalogs` の `fields` に `"modeId": "MODE_ID"`
5. `tools/satellite_editor.html` で、モードを共有したい衛星だけ紐付ける

- 紐付けの行を入れるまで、計算は何も変わらない

### 衛星とモードの ID を振る

[識別符号を付ける](#識別符号を付ける)の `assign_ids.py` が、前からあるすべての行に `SAT-000001`・`MODE-000001` の形の番号をまとめて振り、足した行にも振る仕組みを作る。この 2 つの表だけなら `--table TBL_SATELLITE --table TBL_SENSOR_MODE` を付ける。

- モードごとに行を分けた衛星（`NORAD_ID` が同じ行。空なら `SAT_NAME` が同じ行）には同じ `SAT_ID` を振る
- 衛星は 1 機を何行かに分けられるので、同じ `SAT_ID` を止めるルールは作らない。違う衛星の行が同じ番号のとき・同じ衛星の行の番号が違うときは、実行のたびに一覧で出す（ArcGIS Pro で行をコピーすると番号も写る）
- ルールがなくても、編集ツールは衛星・モードを足すときと紐付けるときに、空の ID に番号を振る（いちばん大きい番号の次なので、最後の番号の行を消すと、その番号がまた使われることがある。ルールならシーケンスなので使い回さない）

## 識別符号を付ける

すべての表の行を 1 つに決まる[識別符号](admin/esri-tables.md#識別符号)で指せるようにし（2026-12-25 に追加）、チームなど名前で指していた所を ID に替える。するまでは今まで通り名前で動くので、作業の日は都合に合わせてよい。

**全員の MIKAGE を新しい版にしてから行う**。前の版は名前の横の ID を書かないので、チームを替えた行に前のチームの ID が残り、新しい版で前のチームに見える。

1. ArcGIS Server のサービスを止める（参照で公開しているとき。属性を足す間、表がロックされるため）
2. `create_tables.py` をもう一度実行する。番号の列（`TEAM_ID` など）と、指す側の ID の列が足され、[グローバル ID の 12 表](admin/esri-tables.md#識別符号)に `GLOBALID` が足される。前からある行にグローバル ID が付かなかった表があれば、件数が出る（ArcGIS の公式の説明に、前からある行に付くとの明記はない。先に試しの DB で確かめる）
3. `assign_ids.py` を試し実行し、一覧を確かめてから実行する

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" assign_ids.py --workspace C:\gis\connections\mikage_owner.sde --dry-run
"C:\Program Files\ArcGIS\Pro\bin\Python\scripts\propy.bat" assign_ids.py --workspace C:\gis\connections\mikage_owner.sde
```

4. 参照で公開しているなら、`publish_service.py publish` で上書き公開する（足した列は、公開し直すまで MIKAGE から見えない）
5. ダッシュボード用のビューを使っているなら、`dashboard_views_oracle.sql` を流し直す（`VW_PLAN_HISTORY`・`VW_PLAN_REQUEST_DAY`・`VW_PLAN_FIXED_POINT` がチームを `TEAM_ID` で引き、いまの名前で出す。[ダッシュボード](arcgis-dashboards.md)）

`assign_ids.py` がすること（ArcGIS Pro の Python、データ所有者の .sde。何度実行してもよく、2 回目からは足りないものだけ）:

- **番号**: ID が空の行に、`OBJECTID` の順で、今ある番号のいちばん大きいものの次から振る（今ある番号は変えない）。次の番号からの Oracle のシーケンス（`SEQ_TEAM_ID` など）と、挿入・更新で ID が空なら次の番号を振る計算ルール（`MIKAGE_TEAM_ID` など）を作る。属性ルールに要るグローバル ID も足す
- **シーケンスを使う権限**: 計算ルールは書き込むユーザー（公開に使うユーザー）の接続で次の番号を取り、Oracle ではほかのユーザーのシーケンスを使うのに `SELECT` の権限が要る。ないと番号の空の行の保存が断られるので、表に書き込める（`INSERT`・`UPDATE` の権限のある）ユーザー・ロールに `GRANT SELECT ON SEQ_…` を付ける。あとから `create_tables.py --grant-edit` でユーザーを足したら、もう一度実行する
- **同じ番号を止めるルール**（`MIKAGE_TEAM_ID_UNIQUE` など）は、人が見て指す台帳だけに作る。出力履歴や検出結果のような記録の表は行が多く、1 行足すたびに全部の行と比べると遅いので作らない（番号はシーケンスからなので重ならない）
- **名前の横の ID**: 撮像依頼の `REQUEST_GROUP` の横の `TEAM_ID` に、チームの表の同じ名前の行の `TEAM_ID` を入れる（大文字・小文字と前後の空白は区別しない）。出力履歴・撮像の範囲・承認の記録・上限の配分とその記録・共有の関心地域・管理番号リスト・利用者・親チームも同じ。年間撮像上限（配分とその記録の `QUOTA_ID`）・結合ルール（チームの `JOIN_RULE_IDS`）・ジオフェンス（通報の条件の `GEOFENCE_ID`）・衛星（衛星名の対応表と障害情報の `SAT_ID`。衛星名は英数字だけを比べる）も入れる
- **一致しない名前は埋めずに一覧に出す**: 「チームの表にない名前: 「旧第1班」34 件」のように出る。チームを改名する前の履歴なら、`--old-name チーム 旧第1班=第1班` を付けてもう一度（何度でも書ける）。なくなったチームの名前は空のままでよい（名前で判定する）。種類は「チーム」のほか「結合ルール」「ジオフェンス」「衛星」。障害情報をシリーズ名や NORAD 番号で書いた行も「衛星の表にない名前」に出るが、そのままでよい（名前で判定する）
- **同じ名前のチームが 2 行以上**: どちらか決められないので埋めない。MIKAGE の「チーム…」で開いて保存すると 1 行にまとまる
- 作成者・更新者の 4 属性は変えない。`--table TBL_USERS` でその表だけ（指す先のチームの表の番号も）、`--fill-only` で番号と ID を入れるだけ（シーケンス・ルールなし）
- 番号を振る仕組みは[地名の管理番号](#属性ルール地名の管理番号の自動付番)と同じ（`tools/arcgis/numbering.py`。名前の横の ID は `linking.py`）

付けたあとは:

- 名前の横の ID は MIKAGE が書くたびに入れる。ダッシュボードの共有の相手（`SHARED_WITH`）は、次に共有を変えたとき・チームを改名したときに入る
- ArcGIS Pro で依頼などのチームを直すときは、名前だけでなく `TEAM_ID` も直す（空にすれば名前で判定する）。ID が残っていると ID のほうが勝つ。もう一度 `assign_ids.py` を実行すると、名前と ID が違う行を一覧に出す。ArcGIS Pro だけで直す通報の条件は、名前だけ直せばよい（MIKAGE は今ある名前を先に見る。ID は次の `assign_ids.py` で名前に合わせる）
- ArcGIS Pro でチームの名前を変えても、紐付けは切れない（MIKAGE では今の名前で出る）。ほかの表に書いてある名前の列もそろえるなら、MIKAGE の「チーム…」で変える
- ArcGIS のダッシュボードが表（`TBL_REQUEST_HISTORY` など）を直接読むと、書いたときの名前が出る。いまの名前で数えるなら、ダッシュボード用のビューを使う

## 地上局・処理の工程の表を足す

[入手時間の試算](features/plan.md#入手時間の試算groundstations)（2026-12-25 に追加）は、衛星ごとに使える地上局と、受信から登録までの処理の工程を表に持つ。[衛星とモードの紐付け](#衛星とモードの紐付けの表を足す)の表と一度に足せる（`create_tables.py`・`assign_ids.py`・上書き公開はどれも 1 回でよい）。

1. プラグインを新しくして `create_tables.py` をもう一度実行する。[`TBL_GROUND_STATION`](admin/esri-tables.md#tbl_ground_station地上局)（ポイント）・[`TBL_GROUND_STATION_LINK`](admin/esri-tables.md#tbl_ground_station_link地上局の紐付け)・[`TBL_PROCESS_STEP`](admin/esri-tables.md#tbl_process_step処理の工程) が足される
2. [`assign_ids.py`](#衛星とモードの-id-を振る) を実行する。衛星に `SAT_ID` が振られ（地上局の紐付けは衛星を `SAT_ID` で指す）、地上局・工程の行を足したときに `GS-000001`・`STEP-000001` の形の番号を振る仕組みができる
3. `publish_service.py publish` で上書き公開する（新しい表のレイヤー番号は 65〜67）
4. 設定ファイルに `groundStations`（`url` が 65、`links` が 66、`steps` が 67）と、`satelliteCatalogs` の `fields` に `"satId": "SAT_ID"` を足す。前の書き方（座標の配列）は使えないので、その地上局は次の手順で入れ直す
5. `tools/satellite_editor.html` で入れる: 左上の「地上局」で地上局と、システムごとの下ろせる地上局。1 機だけ違うなら、その衛星の「下ろせる地上局」で選ぶ。「処理の工程」で画像化処理・システム間転送・検疫などの標準と長めの分
6. QGIS の「入手時間の試算…」で、衛星ごとの流れが思ったとおりかを確かめる

- システムごとの紐付けの行は、`requestExports` の `system` と、衛星カタログの衛星システム（`SAT_SYSTEM`）で決まる
- `groundStations` を書くまで、撮像計画の一覧に「登録見込み」の列は出ない

## 1 件ごとの機密区分の列を足す

機密区分（[運用](admin/operations.md#1-件ごとの機密区分)）を 1 件ごとに付けるための列 `SECURITY_LEVEL`（`Text` 64、2026-12-23 に追加）と、[情報の種類](admin/operations.md#レベルと情報の種類)の列 `SECURITY_CATEGORY`（`Text` 255、2026-12-24 に追加）は、プラグインを新しくして `create_tables.py` をもう一度実行すると、次の 8 つの表に足される（参照で公開しているなら続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、それぞれに「フィールドの追加」で名前 `SECURITY_LEVEL`・エイリアス「機密区分」・型「Text」・長さ 64・NULL を許可と、名前 `SECURITY_CATEGORY`・エイリアス「情報の種類」・型「Text」・長さ 255・NULL を許可。

`TBL_IMAGE_CATALOG`・`TBL_OBSERVATION`・`TBL_OBSERVATION_AREA`・`TBL_REFERENCE_INFO`・`TBL_ALERT_LOG`・`TBL_HANDOVER_MEMO`・`TBL_EVENT_LINK`・`TBL_SATELLITE`・`TBL_TICKET`（プロジェクトの上限 `SECURITY_LEVEL_MAX` は `TBL_TICKET_PROJECT`。チケット管理の表と一緒に作られる）

- 前からある行は空のままでよい（表の区分と同じ）。列を足すまでは、MIKAGE はすべて表の区分で扱う（観測記録と参考情報の「機密区分」の欄は出ない。`SECURITY_CATEGORY` だけないときは「情報の種類」の欄だけ出ない）
- 画像カタログに連携元の区分を入れるのは、画像を登録する側の処理。値は設定ファイルの `classification.levels` の `code`（[符号](admin/operations.md#区分の符号と日本語英語の名前)。書いていなければ `name`）と同じ文字にする（全角・半角の違いは同じとみなす）。情報の種類は `categories` の `code` を `,` で区切る（`B,T`）。決まりのちがう外部のカタログは、列を足さずに、設定ファイルの `imageCatalogs` の `securityLevel` の[対比表](admin/operations.md#外部の画像カタログの対比表)で振り分ける。MIKAGE は画像カタログに書かない
- 画像の区分を MIKAGE に読ませるには、設定ファイルの `imageCatalogs` のそれぞれの `fields` に `"securityLevel": "SECURITY_LEVEL"` と `"securityCategory": "SECURITY_CATEGORY"`（別のサービスで名前が違うときはその列の名前）を書く。**書かないと、画像ごとの区分は使われず、表の区分になる**。衛星も同じで、`satelliteCatalogs` の `fields` に書く。値は `tools/satellite_editor.html` で入れる

## 確認範囲をなくす

確認範囲（見終わった範囲）は 2026-12-05 に廃止した（tsudo「確認範囲は都度作るのも面倒」）。見終えたことは担当の完了で残り、AI 学習の背景には担当を完了した画像の全体（不可範囲を除く）を使う（[観測記録](features/observations.md#観測記録)）。`TBL_OBSERVATION_AREA` は不可範囲と AI の誤検出の表として残る。

本番の移行の手順:

1. 利用者のプラグインを新しくする（表・属性はそのまま。`KIND`・`CLASS_ID` の列は残っていても使わない）
2. ダッシュボードのビューを作り直す（`dashboard_views_oracle.sql`。`VW_OBS_IMAGE_WORK` から `IMAGE_AREAS` を外し、`DONE_EMPTY` は不可範囲だけで決める）
3. （任意）前からある確認範囲の行を消す。新しいプラグインは読まない（`UNSEEN_REASON` も `SOURCE` もない行）。サービスを止めてから:

```sql
DELETE FROM TBL_OBSERVATION_AREA WHERE UNSEEN_REASON IS NULL AND SOURCE IS NULL;
COMMIT;
```

## 画像の評価の雲量を可視率に替える

画像の評価（`TBL_IMAGE_REVIEW`）の `CLOUD_PCT`（雲量）は 2026-12-11 に `VISIBLE_PCT`（可視率（%）、`Double`）に替えた（tsudo「雲率を可視率って表現にして、%は10ステップで入力したい」）。可視率は、その地名が雲・霞・影などに隠れず見えている割合で、窓では 0〜100 の 10 刻みで選ぶ。新しいプラグインは `CLOUD_PCT` を読まない。

本番の移行の手順:

1. プラグインを新しくして `create_tables.py` をもう一度実行する（`VISIBLE_PCT` が足される。参照で公開しているなら、サービスを止めてから実行し、続けて `publish_service.py publish` で上書き公開）。ArcGIS Pro で足すときは、`TBL_IMAGE_REVIEW` に「フィールドの追加」で名前 `VISIBLE_PCT`・エイリアス「可視率（%）」・型「Double」（精度 38・スケール 8）・NULL を許可
2. 前からある行の雲量を可視率に移す（100 − 雲量 を 10 刻みに丸める）。サービスを止めてから:

```sql
UPDATE TBL_IMAGE_REVIEW SET VISIBLE_PCT = ROUND((100 - LEAST(100, GREATEST(0, CLOUD_PCT))) / 10) * 10
 WHERE CLOUD_PCT IS NOT NULL AND VISIBLE_PCT IS NULL;
COMMIT;
```

3. （任意）`CLOUD_PCT` を消す（ArcGIS Pro の「フィールドの削除」）。残っていても使わない

- 評価日時（`REVIEWED_AT`）・評価者は変えない
- 列を足すまで、窓の「可視率」は保存されない（ほかの列は保存できる）

## OSM の建物を取り込む（建物台帳・見通し）

[建物台帳](features/buildings.md#建物台帳buildings)（`TBL_BUILDING`）と、見通し（[撮像計画](features/plan.md#見通し開口部すき間から中が見える回)）が窓を作る建物の表（`TBL_BUILDING_3D`・`TBL_BUILDING_OPENING`・`TBL_BUILDING_AREA_LINK`）を、OpenStreetMap の建物から作る（tsudo 2026-11-29）。手で直した値は取り込みをやり直しても上書きしない。

1. ブラウザで `tools/osm_buildings.html` を開く（ライブラリ不要。OSM のデータと背景の地図はネットから）
2. 地図を四角く囲む（2 km 四方まで）か「いまの表示範囲」で範囲を決め、「OSM から読む」。読むもとは Overpass API（既定 `https://overpass-api.de/api/interpreter`、別のサーバーも可）か OSM API（`api.openstreetmap.org`、5 万点まで）。ネットにつながらない PC では、ほかで保存した `.osm`（XML）か Overpass の JSON を「ファイル」で読む
3. 地図（LOD ごとの色、点線は高さが推定）と「3D」で確かめる。建物をクリックすると高さを直したり、「壁をクリックして口を足す」で窓・扉を足したりできる
4. 「ArcGIS に取り込むファイルを保存」で `mikage_buildings_<日付>_<緯度>_<経度>.json` を保存し、ArcGIS Pro の Python で、まず `--check` で点検してから取り込む

```bat
%PROPY% import_buildings.py --file mikage_buildings_20261129_35.295_139.755.json --workspace C:\gis\connections\mikage_owner.sde --check
%PROPY% import_buildings.py --file mikage_buildings_20261129_35.295_139.755.json --workspace C:\gis\connections\mikage_owner.sde
```

`--check`（`--dry-run` も同じ）は**表に何も書かずに**点検して結果を出す（2026-11-30 から。前は 3D の作り方を試すだけで OBJ を作っていた）:

| 見出し | 見ること |
| --- | --- |
| ファイル | 建物の数（LOD ごと）・口の数・OSM を読んだ日・範囲 |
| 接続 | `.sde` の種類・インスタンス・ユーザー・バージョン |
| 表 | 7 つの表（台帳・変更の記録・3D・口・地名との紐付け・地名・カテゴリー）があるか、形状の種類（台帳と変更の記録はポリゴン、3D はマルチパッチ、口はライン）、書くのに要る列、座標系、バージョン対応。ない列は「! ない列」に出す（その値は入れない） |
| 形と、取り込むと変わること | 全部の建物の平面形・口の線を表の座標系で作れるか、3D（マルチパッチ）を作れるか（取り込みと同じ入れ方で、一時のファイル ジオデータベースの 3D の表と同じ列の表に試しに入れて消す）、台帳に足す・値が変わる建物の数、手で直してあって残す項目、3D を入れ替える数、口を足す・直す数、紐付けの数 |
| 結果 | 「×」の数。「× なし」ならそのまま取り込める。× があれば終了コード 1 |

一時フォルダのシェープファイルと、一時のファイル ジオデータベース（`arcpy.env.scratchGDB`）の表は作って消す。.sde の表には書かない。

作り方（質問カードの答え、tsudo 2026-11-29）:

| 項目 | どう作るか |
| --- | --- |
| 高さ | `height` のタグ。なければ `building:levels`（階数）× 階の高さ（既定 3 m）。なければ種類（`building=*`）ごとの既定（画面で変えられる）。推定した建物は出典が「OSM（高さは階数から推定）」「OSM（高さは種類から推定）」 |
| 屋根（LOD2） | `roof:shape` のタグがある建物だけ。切妻・寄棟・方形・片流れ（ほかの形は近い形、出典に「屋根は近い形」）。屋根の高さは `roof:height`・`roof:levels`、なければ短い辺の半分 × tan 30°（6 m まで、出典に「屋根の高さは推定」）。タグがなければ平らな箱（LOD1）。推定の屋根は作らない |
| 扉（LOD3） | 壁の途中にある出入口（`entrance=*`・`door=*` の点）を壁の穴にし、口（`TBL_BUILDING_OPENING`、種類「扉」、開閉「不明」）にもする。大きさは `width`・`height` のタグ、なければ出入口の種類ごとの既定（格納庫の正面・搬入口は 10 × 6 m）。角にある出入口は口にしない。穴の下端は地面から 0.1 m 上（壁のリングの穴にするため）、口の下端は 0 m |
| 部分 | `building:part` があれば輪郭の代わりに部分ごとの高さ（`min_height`・`building:min_level` も）。`building=roof`（柱だけの屋根）は屋根の面だけ |
| ID | `BUILDING_ID` は `OSM-w123456`（way）・`OSM-r123`（relation）、口は `OSM-n123456`（出入口の点）、画面で足した口は `OSM-w123456-o…` |

取り込み（`import_buildings.py`）がすること（ファイルにある建物だけ。何度実行してもよい）:

- 建物台帳（`TBL_BUILDING`）: ない建物は足し、ある建物は値を直す。**手で直した項目（`MANUAL_FIELDS` に名前がある項目。外形は `SHAPE`）とメモはそのまま**。名前・高さ・軒の高さ・屋根の形と棟の向き（下）・階数（`building:levels`）・地面の標高・高さのもと（`HEIGHT_SOURCE`: 上の出典「OSM（高さは階数から推定）」など）・外形を入れ、`SOURCE` は「OSM」、`SOURCE_DATE` は OSM を読んだ日
- 用途（`CATEGORY_ID`）: OSM の `building` の値（`warehouse`・`hangar` など）を地域のカテゴリー（`TBL_AREA_CATEGORY`、ネームドエリアの分類と同じ表）の英語名 `CATEGORY_NAME_EN` と大文字小文字を区別せずに突き合わせる。合うカテゴリー（有効なもの）がなければ用途は変えない。建物の用途を使うなら、カテゴリーの表に英語名が OSM の値の行（例: 倉庫 / `warehouse`）を足しておく
- 状態（`BUILDING_STATE`）: `building=construction` は「建設中」、ほかは「使用中」（手で直していなければ OSM に合わせる）
- 変更の記録（`TBL_BUILDING_CHANGE`）: 足した建物は `ADDED`、直した項目ごとに 1 行（前の値・後の値、`CHANGE_SOURCE` は「取り込み（OSM 2026-11-29）」）。外形の変更は前の外形を形に残す。表がなければ記録は残らない（台帳は直す）
- 範囲（ファイルの範囲）の中の台帳の OSM の建物（`OSM-` で始まる ID、解体済みは除く）でファイルにないものは、**消さずに**数と ID を出す。解体か OSM から消えただけか、画像で確かめてドック「建物」で状態を「解体済み」にする
- 屋根の形（`ROOF_SHAPE`）と棟の向き（`ROOF_DIRECTION`）: 部分（`building:part`）のない、地面に立つ 1 棟だけに入れる（2026-11-30 から。プラグインが台帳の数値から形を作るため）。平らな箱は「陸屋根」、片流れの向きは `roof:direction`、`roof:orientation=across` の切妻・寄棟は棟の向き。部分のある建物と柱だけの屋根は空のまま（3D の行を使う）。2026-11-29 までに保存したファイルでは、この 2 列は変えない
- 3D: 同じ `BUILDING_ID` の行を入れ替える。`SOURCE` は上の出典、`SOURCE_DATE` は OSM を読んだ日。台帳の高さを手で直した建物は、プラグインが 3D の軒と屋根を台帳の高さに上げ下げする
- 口: 同じ `OPENING_ID` の行は形・大きさだけ直し、開閉（`OPEN_STATE`・`STATE_DATE`・`STATE_SOURCE`）・名前・メモは残す（担当が確かめた開閉を消さない）。ファイルにない OSM の口は残して数だけ出す（対象が見ているかもしれないため）
- 地名との紐付け: 建物の中心が地名（`TBL_NAMED_AREA`）のポリゴンに入れば「所属」。このスクリプトが作った紐付け（`SOURCE` が「建物の取り込み（自動）」）だけ入れ替え（同じ建物と地名の行がほかにあれば作らない。MIKAGE の建物ドックで外した紐付けは `LINK_KIND`「外した」の行で残るので作り直さない）、手で入れた紐付けは残す。`--no-links` で作らない
- 標高: `--dem <ラスター>` で建物の中心の標高を `BASE_ELEVATION` に入れ、3D をその高さに置く。なければ 0（プラグインは点のまわりの地面を平らと見る）
- 3D の書き込み（2026-11-30、2026-12-01 に直した）: ArcPy には点からマルチパッチを作る方法がない（`arcpy.AsShape` が作れるのは点・マルチポイント・ライン・ポリゴンだけ。最初の版はこれでマルチパッチを作ろうとしていて、SDE への取り込みが「unsupported geometry type」で止まった）。次の版はシェープファイルを ArcPy のカーソルで読んで入れていたが、ArcGIS Pro 3.3.2 でまた「unsupported ジオメトリ」になった（ArcPy の Python の形ではマルチパッチを確かに扱えない）。そこで今は、**形はジオプロセシングのツールだけで動かす**:
  1. マルチパッチのシェープファイル（Esri の Shapefile Technical Description の MultiPatch。面ごとに外側の輪、扉・窓の穴は内側の輪。WGS84）を一時フォルダに書く（`--method shapefile`。拡張機能は要らない）。だめなら建物ごとの OBJ を書いて「3D ファイルのインポート」で読む（`--method obj`。3D Analyst が要る場合がある。PLATEAU の面のように三角形のない面は三角形に分ける）
  2. 「追加（Append）」で一時のファイル ジオデータベース（`arcpy.env.scratchGDB`）のマルチパッチの表（3D の表の座標系）に入れる。座標系はツールが変える
  3. 作った形の高さを確かめる（ArcPy が形を読めない版では確かめずに使う。「! 作った 3D の形を ArcPy で読んで高さを確かめられない」と出る）
  4. 一時の表に 3D の表と同じ列（`BUILDING_ID`・`LOD`・`BASE_ELEVATION`・`SOURCE` など）を足して値を入れ（形には触らない）、「追加（Append）」で `TBL_BUILDING_3D` に入れる。だめなら 1 棟ずつカーソルで入れてみる（「! 3D を追加（Append）で入れられない（1 棟ずつ入れてみる）」と出る）

  どちらの作り方でも作れなければ 3D は書かずに台帳・口・紐付けだけ入れる（プラグインは台帳の外形・高さ・屋根の形で立体を作る）。終わりの数に「3D の入れ方」（追加（Append）か 1 棟ずつ）を出す。エラーには、スクリプトのどこ（関数と行）で止まったかも付く（「…（_append_3d の 1234 行目: …）」）
- 3D の行は、入った建物だけ前の行を消す（入れ替え）。1 棟ずつ入れるときは、表が断った建物は前の 3D を残して数とはじめのエラーを出す（1 棟も入らずに 3 棟続けて断られたら残りは試さない）。3D が入らなくても台帳・口・紐付けは入れる
- 形状の種類が違う表・書くのに要る列がない表には書かない（「! … 入れない」と出す）
- 書き込みは 1 回の編集で行う。途中でエラーになれば「× TBL_…（…）の「…」で止まった: …」と出し、.sde ではその回の書き込みを全部取り消す（表は元のまま。ファイル ジオデータベースでは止まる前に書いたものが残る）

OSM のデータは ODbL（© OpenStreetMap contributors）。表やそこから作った図を外に出すときは出典を書く。

### 台帳の数値から 3D を作り直す（ArcGIS Pro）

プラグインの「立体の編集」（ドック「建物」）は、保存のとき台帳の数値と口から作った 3D を `TBL_BUILDING_3D` にも書く。サービスがマルチパッチの編集を受けない（編集が無効・形を変えられない設定・サーバーが断った）ときは、台帳の数値（屋根の形・棟の向き・棟と軒の高さ・階数）と口だけ保存し、「3D の表には書かなかった」と理由を出す（見通しは台帳の数値から形を作るので、窓の計算はそのままでよい）。3D の表も合わせたいときは、ArcGIS Pro の Python で台帳から作り直す（2026-11-30 tsudo のカード「プラグインからも書く」: 受けないサーバーではこのスクリプトで）:

```bat
%PROPY% import_buildings.py --from-ledger --workspace C:\gis\connections\mikage_owner.sde --dry-run
%PROPY% import_buildings.py --from-ledger --workspace C:\gis\connections\mikage_owner.sde
%PROPY% import_buildings.py --from-ledger --workspace C:\gis\connections\mikage_owner.sde --ids BLD-0001,BLD-0002
```

- 屋根の形（`ROOF_SHAPE`）のある建物（`--ids` でその建物だけ）の 3D を、台帳の屋根の形・棟の向き・棟と軒の高さと口（`TBL_BUILDING_OPENING`）から作り、`TBL_BUILDING_3D` のその建物の行を入れ替える。`SOURCE` は「MIKAGE（数値から）」、`BASE_ELEVATION` は台帳の地面の標高
- 形の作り方はプラグインと同じ（`mikage/core/building_shape.py` を読む。MIKAGE のフォルダーの `tools/arcgis` から実行するか、`building_shape.py` をスクリプトの隣に置く）。同じ数値ならプラグインが書く形と同じになることをテストで確かめている
- 屋根の形のない建物の 3D（OSM・ArcGIS Pro で作ったもの）はそのまま。マルチパッチの書き方は上の取り込みと同じ（`--method`）
- `--dry-run` で数（屋根の形のある建物・口）と形のメモだけ出す。`TBL_BUILDING` に `ROOF_SHAPE` がなければ止まる（`create_tables.py` をもう一度実行する）

## PLATEAU の建物を取り込む（建物台帳・見通し）

国土交通省の 3D 都市モデル（Project PLATEAU）の建物を、OSM と同じ表（建物台帳・3D・口・地名との紐付け・変更の記録）に入れる（2026-12-01 tsudo「プラトーも取り込めるようにしたい。取得方法は、サイト作るのではなく、既存のプラットフォームから取得し、ミカゲもしくはArcPyから流し込む感じ？」）。質問カードの答え:

- 流し込みは **ArcPy から**（`import_buildings.py --plateau`。プラグインの画面はない）。ArcGIS Pro は Data Interoperability 拡張機能がないと CityGML を読めないので、スクリプトが CityGML を標準ライブラリで読む（`plateau_buildings.py`）
- OSM で入れた建物と同じ場所の PLATEAU の建物は **PLATEAU で上書き**（下の「OSM の建物との重なり」）

### データを用意する

どれか 1 つ:

1. **市区町村の zip**: G空間情報センター（<https://www.geospatial.jp/ckan/>）で「3D都市モデル（Project PLATEAU）」と市区町村名を探し、CityGML の zip（`13101_chiyoda-ku_city_2024_citygml_1_op.zip` のような名前）を落とす。展開しなくてよい（展開したフォルダーでもよい）。大きな市の zip は数 GB になる。建物は中の `udx/bldg/<メッシュ番号>_bldg_6697_op.gml`（3 次メッシュ、約 1 km 四方ごと）で、`--mesh` でメッシュを選ぶ（6 桁の 2 次メッシュを渡すとその中の全部。**`--mesh` を省くと zip・フォルダーの全部のメッシュ**）
2. **gml を 1 つ**: zip の中の `udx/bldg/…_bldg_….gml` を 1 つ渡す
3. **データカタログから落とす**（`--fetch-plateau`）: PLATEAU のデータカタログ（`https://api.plateauview.mlit.go.jp/datacatalog/`。登録は要らない）でメッシュ番号か範囲（西,南,東,北 の経度・緯度）の建物の gml を探し、新しい年度のものを落として読む（1 メッシュ 1〜40 MB ほど）。ArcGIS Pro の PC からネットに出られるとき。落としたファイルは読んだら消す（`--download-to <フォルダー>` で残す。もう一度実行すると落としてあるものは使う）

```bat
%PROPY% import_buildings.py --plateau D:\plateau\13101_chiyoda-ku_city_2024_citygml_1_op.zip --mesh 53394525,53394526 --workspace C:\gis\connections\mikage_owner.sde --check
%PROPY% import_buildings.py --plateau D:\plateau\13101_chiyoda-ku_city_2024_citygml_1_op.zip --mesh 53394525,53394526 --workspace C:\gis\connections\mikage_owner.sde
%PROPY% import_buildings.py --fetch-plateau 53394525 --workspace C:\gis\connections\mikage_owner.sde --check
%PROPY% import_buildings.py --fetch-plateau 139.75,35.67,139.77,35.69 --download-to D:\plateau\dl --workspace C:\gis\connections\mikage_owner.sde
```

`--check` は OSM のときと同じ（表には書かない）。読んだ gml ごとの建物の数、入れない建物（3D の面がないなど）、ID を引き継ぐ建物も出る。範囲（`--fetch-plateau` の西,南,東,北）で探したときは、平面形の中心がその範囲に入る建物だけ入れる。メッシュ番号は zip の中のファイル名か、地理院地図などの「地域メッシュ」で見る。

`--mesh` を省いたとき（市全体。2026-12-01 tsudo「メッシュ番号を省略したら全てインポートするようにしておいて」）や、たくさんのメッシュを渡したときは、**1 万棟ほどずつメッシュ（gml）の切れ目で分けて、1 回ずつ読んで入れる**（市全体の数十万棟を一度に読んで 1 回の編集で書かないため）。出力は「── 1 回目: メッシュ 52350440〜52350451（12 個）・建物 10,234 棟」のように回ごとに出て、終わりに全部の数を出す。書き込みは回ごとに 1 回の編集で、途中の回で止まればその回だけ取り消し、前の回までは入っている（「N 回目までは入れてある」）。**続きは、同じコマンドに `--from <止まった回>` を付けて実行する**（2026-12-01 tsudo「68 回目で止まって、再度やるにもまた頭から再登録になる」→ 質問カード「回の番号で続きから」）。止まったときの出力に「続きは、同じコマンドに --from 68 を付けて実行する」と出る（SDE のエラーでも、Ctrl+C で止めても）。前の回は、同じ回の切れ目にするために gml を読むだけで、表には書かない（読む時間はかかるが、書くよりずっと短い）。`--plateau`・`--mesh`・`--fetch-plateau` はそのときと同じにする（違うと回の切れ目が変わる）。試し直しはしないので、接続が切れたなどで止まったら、直してから `--from` で続ける。頭から全部を実行し直してもよい（入れた建物は同じ建物として直すだけ）。`--check` も回ごとに点検し、終わりに × の合計を出す。市全体は時間がかかるので、はじめは `--mesh` で 1〜2 メッシュを入れて様子を見る。

### 読み方

| 項目 | どう作るか |
| --- | --- |
| ID | `BUILDING_ID` は `PLATEAU-` + PLATEAU の建物 ID（`uro:buildingID`。例 `PLATEAU-13101-bldg-12345`）。ないときは `gml:id`。口は `PLATEAU-` + 扉・窓の `gml:id` |
| 平面形 | `bldg:lod0FootPrint`（なければ `lod0RoofEdge`、LOD1 の底、LOD2 の地面の面）。穴のある外形も |
| 3D | いちばん細かい LOD（1〜3）の面。LOD1 は箱、LOD2 は屋根・壁・地面の面、LOD3 はさらに細かい面。部分（`bldg:BuildingPart`）・付属物の面も。屋内（LOD4）は読まない。テクスチャーは読まない |
| 扉・窓（LOD3） | 壁の `bldg:Door`・`bldg:Window` を口（`TBL_BUILDING_OPENING`、種類「扉」「窓」、開閉「不明」）にする。PLATEAU の壁は扉・窓の所が空いているので、扉・窓の面を入れなければ 3D の穴になる。口の線は扉・窓の水平にいちばん離れた 2 点、下端・上端は足もとから、向きは建物の外向き |
| 高さ | 3D の面の高さの幅（いちばん高い所 − 地面）。計測高さ（`bldg:measuredHeight`）とは数 cm しか違わない。台帳の高さと 3D の高さが違うと見通しが屋根を上げ下げするので、3D に合わせる。高さのもとは「PLATEAU（計測高さ）」。計測高さが不明（-9999）の建物は PLATEAU の LOD1 が仮の 3 m の箱で、高さのもとは「PLATEAU（高さは不明。LOD1 は仮の高さ）」 |
| 軒の高さ | 屋根の面のいちばん低い所（LOD2 があれば LOD2 の屋根。LOD1 は高さと同じ） |
| 屋根の形 | 空にする（`ROOF_SHAPE`・`ROOF_DIRECTION`）。見通しは PLATEAU の 3D を使う（屋根の形が台帳にあると、3D の行を使わずに数値から形を作るため）。手で直していればそのまま |
| 階数 | `bldg:storeysAboveGround`（9999 は不明で空） |
| 地面の標高 | 3D のいちばん低い所（T.P.、東京湾平均海面からの高さ）を `BASE_ELEVATION` に。3D もその高さに置く。`--dem` は使わない |
| 用途 | `bldg:usage` のコード（401 業務施設・411 住宅・431 運輸倉庫施設・441 工場 など。zip かフォルダーに `codelists/Building_usage.xml` があればその名前）を、OSM の `building` の値（`office`・`house`・`warehouse`・`industrial` など）に直してカテゴリーの英語名（`CATEGORY_NAME_EN`）と、合わなければ PLATEAU の用途の名前をカテゴリー名（`CATEGORY_NAME`。例「工場」）と突き合わせる |
| 出典 | `SOURCE` は「PLATEAU 千代田区 2024年度」（データカタログの市区町村名か、zip の名前の「13101 chiyoda-ku」と年度。gml だけでは市区町村コード）、`SOURCE_DATE` と状態の確認日はデータの作成日（`core:creationDate` のいちばん新しい日）。変更の記録の確認のもとは「取り込み（PLATEAU 千代田区 2024年度 2024-01-10）」 |
| 座標 | EPSG:6697（JGD2011 の緯度経度＋標高）を WGS84 としてそのまま使う（違いは数 cm） |

### OSM の建物との重なり

外形が「小さいほうの外形の半分以上」重なる建物を同じ建物と見る（2026-12-01 tsudo の質問カード「PLATEAU で上書き」）:

- PLATEAU の取り込み: 台帳に同じ ID（`PLATEAU-…`）がなければ、重なる OSM か PLATEAU から入れた建物（ID が `OSM-` か、出典が「OSM」「PLATEAU」で始まる。解体済みは除く）の **ID を引き継いで** 値と 3D を PLATEAU にする（手で直した項目・メモ・口の開閉は残る。OSM の扉の口も残る）。1 つの建物を引き継ぐのは、いちばん重なる PLATEAU の建物 1 棟だけ
- 手で入れた建物（`BLD-…` など、OSM・PLATEAU 以外）と重なる PLATEAU の建物は **入れない**（手の建物を残す）。「! 手で入れた建物と重なるので入れない PLATEAU の建物」に出るので、画像で確かめて手の建物を直すか消してから入れ直す
- あとの OSM の取り込み: 出典が「PLATEAU」で始まる建物（OSM の ID を引き継いだものも）は台帳・3D・口を変えない。台帳にない OSM の建物で PLATEAU の建物と重なるものは足さない（どちらも数と ID を出す）
- 読んだメッシュ（範囲）の中の、出典が PLATEAU の建物でファイルにないものは消さずに数と ID を出す（新しい年度で消えた建物。画像で確かめて「解体済み」に）
- 地面の標高: PLATEAU の建物は T.P. の標高、OSM の建物は `--dem` なしなら 0 m。混ざると見通しの高さが合わないので、近くに 0 m の OSM の建物があると「! 近くの OSM の建物 … は地面の標高が 0 m」と出る。OSM の取り込みを `--dem` をつけてやり直す

### 出典の書き方

PLATEAU のサイトポリシー（<https://www.mlit.go.jp/plateau/site-policy/>、2026-12-01 に確かめた）: G空間情報センターで公開している 3D 都市モデルのオープンデータの著作権は各地方公共団体にあり、権利表記がない限り「公共データ利用規約（第1.0版）」（PDL1.0。CC BY 4.0 と互換）に沿って使える。台帳や 3D から作った図・資料を外に出すときは出典を書き、加工したことも書く（国土交通省が作ったように見せない）。例: 「出典：「3D都市モデル（Project PLATEAU）千代田区（2024年度）」（国土交通省）（データのページの URL）を加工して作成」。データのページに個別の権利表記があればそれに従う。

## 外部の 3D モデルを 3D の表に入れる（ArcGIS Pro）

ドック「建物」の立体タブと「3D マップで見る」は、`TBL_BUILDING_3D` の行をそのまま描く（2026-12-06 tsudo のカード「SDE の 3D の表だけ」: プラグインはファイルを直接読まない）。PLATEAU の CityGML は [PLATEAU の建物を取り込む](#plateau-の建物を取り込む建物台帳見通し)。それ以外のモデル（OBJ・COLLADA・glTF・IFC など）は ArcGIS Pro で次のように入れる。

1. **台帳に建物があることを確かめる**: モデルを付ける建物の `BUILDING_ID`（ドック「建物」の詳細に出る）を控える。台帳にない建物は先にドックで外形を描いて足す
2. **モデルをマルチパッチにする**（一時のファイル ジオデータベースに）:
   - OBJ・COLLADA（.dae）・3DS・VRML・OpenFlight: ジオプロセシング「3D ファイルのインポート（Import 3D Files、3D Analyst）」。モデルの座標系を「座標系」に入れる。座標を持たないモデル（原点のまわりの局所座標）は、置く場所のポイント（「配置ポイント」。ポイントの属性にファイル名）を作って渡す。横に寝て入るときは「Y 軸を上方向にする」をオン
   - glTF（.gltf・.glb）・IFC・FBX: ジオプロセシング「3D オブジェクトのインポート（Import 3D Objects、Standard 以上）」で一時の 3D オブジェクト フィーチャクラスに入れる。IFC は「BIM ファイル → ジオデータベース（BIM File To Geodatabase）」でもマルチパッチになる
   - シーンで見て、場所・向き・高さ（地面に乗っているか）を確かめる。ずれていれば「移動」「回転」や、ツールのオフセット・配置ポイントで直す
3. **3D の表の列を足して値を入れる**（一時の表に）: `BUILDING_ID`（1 の ID）・`LOD`（細かいモデルは 3）・`BASE_ELEVATION`（地面の標高。台帳と同じ基準。Z が足もとからの高さなら 0）・`SOURCE`（どこのモデルか。例「設計 BIM（IFC）」。「MIKAGE」で始めない）・`SOURCE_DATE`
4. **`TBL_BUILDING_3D` に追加する**: ジオプロセシング「追加（Append）」で、フィールド マッピングを合わせて入れる。同じ建物の古い行（OSM の LOD1 の箱など）は消す（立体タブと 3D マップはいちばん細かい LOD の行を描くが、見通しはその建物の行を全部使うので、古い箱が残ると口をふさぐ）
5. **QGIS で確かめる**: ドック「建物」でその建物を選び、立体タブに出るか見る（形状の出典が 2 の `SOURCE`）。台帳の高さと違えば「高さ: 台帳 … m・3D … m」と出るので、台帳の高さを 3D に合わせるか、そのままにする（見通しは台帳の高さに屋根を上げ下げする）

- 1 つのモデルに建物がいくつも入っている（街区のモデルなど）ときは、建物ごとに分けてから（シーンで選んでエクスポート、または「分割」）それぞれの `BUILDING_ID` を入れる
- 扉・窓をプラグインで板として見たいときは、`TBL_BUILDING_OPENING` に口を足す（ドック「建物」の「立体の編集」の開口部の表、または取り込みスクリプト）
- 3D オブジェクト フィーチャクラスから `TBL_BUILDING_3D`（ふつうのマルチパッチ）への「追加」は、この手順を書いた時点で実物では確かめていない。入らないときは、一時の表を「フィーチャのコピー（Copy Features）」でマルチパッチにしてから追加するか、モデルを OBJ にしてから「3D ファイルのインポート」で入れる

## SAR シミュレーションの Web ツールを公開する（ArcGIS Enterprise）

ドック「SAR シミュレーション」の「計算する場所: サーバー」で使う Web ツール（[SAR シミュレーション](features/enhance.md#sar-シミュレーションsarsimservice)）。MIKAGE が建物と地形を読んで 250 m 四方の区画に分け、区画ごとのジョブ（.zip）をこのツールに送る。ツールは区画を計算して結果（.zip）を返すだけで、SDE も DEM も読まない（データストアの登録は要らない）。ArcGIS Enterprise 11.3（ArcGIS Pro 3.3 から公開）を前提に書いた。

1. **ツールボックスを置く**: リポジトリの `tools/arcgis/sar_sim/` フォルダー（`MikageSarSim.pyt` と `sar_sim.py` の 2 つ。`sar_sim.py` は `mikage/core/sar_sim.py` と同じ中身で、リポジトリのテストが同じかを確かめている）。フォルダーごと、ほかのデータのない場所（例 `C:\MIKAGE\sar_sim`）にコピーして使う。公開すると、`.pyt` が import する横の `sar_sim.py` も一緒にサーバーへ行く（Esri の説明「Python スクリプトで Web ツールを作成」: import するスクリプトは、ツールボックスと同じフォルダー → `PYTHONPATH` → `PATH` の順に探し、見つかればまとめる）
2. **試しのジョブを作る**: ArcGIS Pro の Python で `"C:\Program Files\ArcGIS\Pro\bin\Python\Scripts\propy.bat" mikage\core\sar_sim.py C:\temp\sar_sim_sample.zip`（30 m の箱の建物 1 棟の小さな区画）
3. **ArcGIS Pro で一度実行する**: カタログでツールボックスを追加し、`SarSimulate` の「区画のジョブ（.zip）」に 2 のファイルを入れて実行。メッセージに「計算の版 1、numpy …」「光線 … 本、… 秒」が出れば動いている
4. **Web ツールとして共有する**: 履歴の 3 の結果を右クリック →「共有」→「Web ツールの共有」
   - 名前 `MikageSarSim`、フォルダは任意（例 `MIKAGE`）。共有先は MIKAGE を使う人のグループ
   - 「構成」→「実行モード」: **非同期**。「メッセージ レベル」: **情報**（失敗の理由が MIKAGE に出る）
   - 「構成」の **アップロード** をオンにする（既定はオフ。オフだと MIKAGE が「区画のファイルをサーバーに送れなかった（Web ツールの「アップロード」が無効…）」と出す）。.zip は既定で受け付ける
   - 「最大使用時間」は既定の 600 秒でよい（区画 1 つは数秒〜1 分ほど。分解能 0.25 m・細かい などで足りなければ上げる）
   - インスタンスの最大数は、設定ファイルの `jobs`（同時に送る区画、既定 4）以上にする
   - 解析で「入力のデータがサーバーにコピーされる」と出るのは 2 の試しのファイルのことで、そのままでよい。ほかのファイルやフォルダーが出たら、1 のフォルダーにほかのファイルがないか見る
5. **確かめる**: ブラウザで `https://<サーバー>/server/rest/services/MIKAGE/MikageSarSim/GPServer` を開き、タスク `SarSimulate` があること、`…/GPServer/uploads/info` が開けることを見る。続けて ArcGIS Pro のカタログの「ポータル」から Web ツール `SarSimulate` を開き、2 のファイルで実行する。メッセージに「計算の版 1、numpy …」が出れば、サーバーで `sar_sim.py` と numpy が読めている（`ModuleNotFoundError: No module named 'sar_sim'` なら `sar_sim.py` が一緒に行っていない）
6. **設定ファイルに書く**: `"sarSimService": {"url": "https://<サーバー>/server/rest/services/MIKAGE/MikageSarSim/GPServer", "jobs": 4}`（[設定ファイル](admin/config-file.md)。設定ファイル作成ツールでは「SAR シミュレーションの Web ツール」）
7. **QGIS で比べる**: ドック「SAR シミュレーション」で小さな範囲（200 m 四方・分解能 2 m など）を「この PC」と「サーバー」で 1 回ずつ計算し、同じ画像になるかを見る（計算は同じもの）

- MIKAGE を新しくして `sar_sim.py` の `VERSION` が変わったら、1〜4 をやり直して上書きで公開する（版が違うと MIKAGE が「サーバーの計算の版（…）が MIKAGE（…）と違う」と出す）
- 送ったジョブのファイルは、MIKAGE が結果を受け取ったら消す（`…/uploads/<itemID>/delete`）。結果のファイルはサーバーのジョブのフォルダ（arcgisjobs）にでき、サーバーの決まりで消える
- サインインは MIKAGE のほかの ArcGIS のサービスと同じ（`signIn` か「設定…」の認証設定）。結果のファイルは Web ツールと同じサーバーからだけ受け取る
- `MikageSarSim.pyt` の文字列（`"…"`）には、ファイルやフォルダーの名前・パスを書かない。Pro は公開のときにスクリプト（と import したスクリプト）の文字列をそれぞれデータの参照か調べ、スクリプトや .aprx から見つかるものはサーバーへコピーする（フォルダーならその中のファイルを全部）。見つかった文字列はサーバーの場所に書き換わることがある（Esri Community の報告）。リポジトリのテストが、2 つのファイルにそういう文字列がないことを確かめる
- ドキュメントで確かめたこと（2026-12-07）: Python ツールボックス（.pyt）のツールは Web ツールとして共有できる。ツールボックスと同じフォルダーの import するスクリプトはまとめて送られる。numpy は ArcGIS Server に既定で入っている。ArcGIS Pro 3.3.1 で、import するスクリプトがサブフォルダーのパッケージ（`bar/baz.py` など）だとまとめられない不具合の報告がある（同じフォルダーの単独のファイルは送られた。`sar_sim.py` は単独のファイル）
- この手順を書いた時点で、実物の ArcGIS Enterprise では確かめていないこと: ArcGIS Pro 3.3 で .pyt と横の `sar_sim.py` を一緒に公開できること（5 で分かる）、サーバーの Python の numpy で動くこと、アップロードの大きさの上限とプロキシ（区画のジョブは数 MB）、ジョブの結果のファイル（arcgisjobs）をトークン付きで受け取れること。うまくいかなければ、MIKAGE のドックに出たメッセージと Server Manager のログを送ってもらえれば直す

## 日次の計算の Web ツールを公開する（ArcGIS Enterprise）

撮像計画ファイル出力の「計算」を行う Web ツール（[日次の計算の Web ツール](daily-webtool.md)。試し）。MIKAGE と統合データ分析のページが、その日の材料（台帳・出力履歴・撮像の範囲・年間上限・衛星・障害情報・雲量予報を読んだもの。.zip）を送り、ツールは材料だけで計算して結果（JSON）を返す。サーバーは何も読まず、何も書かない（データストアの登録も、ArcGIS Server のアカウントの権限もいらない）。ArcGIS Enterprise 11.3（ArcGIS Pro 3.3 から公開）を前提に書いた。

1. **ツールボックスを書き出す**: MIKAGE のプラグインのフォルダの親（例 `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins`）で、ArcGIS Pro の Python から `"C:\Program Files\ArcGIS\Pro\bin\Python\Scripts\propy.bat" -m mikage.core.request.day_tool toolbox C:\MIKAGE\daily`。ほかのデータのない空のフォルダーに `MikageDaily.pyt`・`mikage_daily.py`（MIKAGE の core をそのまま中に入れたもの。約 2.4 MB）・`sample_material.zip`（練習モードのサンプルの材料）ができる
2. **ArcGIS Pro で一度実行する**: カタログでツールボックスを追加し、`DailyPlan` の「材料（.zip）」に `sample_material.zip` を入れて実行（手の変更・書き出しは空）。メッセージに「計算の版 …」「結果 … 文字」が出れば動いている。最初の 1 回は中身を一時フォルダーに広げるので数秒かかる
3. **Web ツールとして共有する**: 履歴の 2 の結果を右クリック →「共有」→「Web ツールの共有」
   - 名前 `MikageDaily`、フォルダは任意（例 `MIKAGE`）。共有先は撮像計画ファイル出力を使う人のグループ
   - 「構成」→「実行モード」: **非同期**。「メッセージ レベル」: **情報**（失敗の理由が呼ぶ側に出る）
   - 「構成」の **アップロード** をオンにする（材料はアップロードして渡す）。.zip は既定で受け付ける
   - 「最大使用時間」は既定の 600 秒でよい（依頼数百件の日で数秒〜数十秒の見込み。軌道の計算が重いときは上げる）
   - 解析で「入力のデータがサーバーにコピーされる」と出るのは `sample_material.zip` のことで、そのままでよい（練習モードのサンプルで、業務のデータは入っていない）
4. **確かめる**: ブラウザで `https://<サーバー>/server/rest/services/MIKAGE/MikageDaily/GPServer` を開き、タスク `DailyPlan` があること、`…/GPServer/uploads/info` が開けることを見る。ArcGIS Pro のカタログの「ポータル」から Web ツール `DailyPlan` を開き、`sample_material.zip` で実行する。結果の `view.text` に「候補 … 件・採用 … 件」が出れば、サーバーで MIKAGE の計算と NumPy が動いている
5. **MIKAGE から使う**: 設定ファイルに `"dailyService": { "url": "https://<サーバー>/server/rest/services/MIKAGE/MikageDaily/GPServer", "use": "server" }` を書く（[設定ファイル](admin/config-file.md)）。統合データ分析の入力の部品「撮像計画ファイル出力」の「計算」が Web ツールで計算する（ドックは今までどおり PC で計算）。Web ツールで計算できなかったときは、状態の文の後ろに「Web ツールで計算できず、この PC で計算: …」とわけが出る。ページから直接呼ぶ（段階 3）ときは、ArcGIS Server の「許可するオリジン」にページのオリジン（`http://127.0.0.1:<analysisPort>`）を入れる

- MIKAGE を新しくしたら、1〜3 をやり直して上書きで公開する（計算は MIKAGE の版ごと。MIKAGE は版が違うツールの答えを使わない）
- 材料は依頼と出力履歴の量で大きくなる（練習モードのサンプルで .zip 約 10 KB。数千件の台帳で数 MB の見込み）。アップロードの上限（既定は大きい）とプロキシの上限に気をつける
- `mikage_daily.py` の文字列には、ファイルやフォルダーの名前・パスを書かない（[SAR シミュレーション](#sar-シミュレーションの-web-ツールを公開するarcgis-enterprise)と同じ。リポジトリのテストが確かめる）。中身の core は、Pro がデータとして調べない形（base85 の文字列）で入れてある
- この手順を書いた時点で、実物の ArcGIS Enterprise では確かめていないこと: ArcGIS Pro 3.3 で .pyt と横の `mikage_daily.py` を一緒に公開できること、サーバーの一時フォルダーに中身を広げられること、実際の日の材料の大きさと計算の時間、ページ（`http://127.0.0.1:<analysisPort>`）からツールを呼べること（オリジンの許可）。手元では Python 3.11＋NumPy 1.26 で、ツールの答えが MIKAGE の計算と同じになることを確かめた。うまくいかなければ、2 か 4 で出たメッセージを送ってもらえれば直す

## 空間 ETL の Web ツールを公開する準備（ArcGIS Enterprise）

統合データ分析のタブ「空間 ETL」で組み立てた処理を、ブラウザから Web ツールとして公開するための準備（[空間 ETL](features/analysis.md#空間-etlspatialetl)、取り決めは [空間 ETL の取り決め](spatial-etl.md)）。試し実行とサービス定義（.sd）作りは、使う人の PC の ArcGIS Pro の Python が行い、公開はブラウザがポータルのトークンで行う。ArcGIS Enterprise 11.3・ArcGIS Pro 3.3 を前提に書いた。

1. **ArcGIS Pro**: 組み立てる人の PC に ArcGIS Pro 3.3。公開先のポータルにサインインしておく（.sd はそのポータル向けに作る）。設定ファイルの `spatialEtl.python` には `C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe`（クローンした環境を使っているなら、その環境の python.exe）
2. **接続とフォルダをデータストアに登録する**: 組み立てで使う SDE の接続ファイル（.sde）と共有フォルダを、フェデレーションしたサーバーのデータストアに登録する（ArcGIS Pro の「共有」→「データストアの追加」、または Server Manager）。設定ファイルの `spatialEtl.connections`・`folders` には、登録したものと同じパス（.sde のファイル、フォルダは UNC の `\\サーバー\共有\…`）を書く。登録していない場所を使う組み立ては、.sd 作りが「サーバーに登録されていないデータがある」で止まる（Pro はそのままだとデータをサーバーへコピーしてしまうため。解析のコード 24011）
3. **サーバーのアカウントが読めること**: Web ツールは ArcGIS Server のアカウントで動く。そのアカウントが .sde の接続先（データベースのユーザー）と共有フォルダに読み書きできること。呼んだ人のトークンは、ツールの中のフィーチャサービスの読み込みには渡らないので、MIKAGE の表は SDE から読む組み立てにする
4. **公開する人の権限**: ポータルでコンテンツを作成し Web ツールを公開できるロール（公開者か、その権限を足したカスタムのロール）。共有するグループのメンバーであること
5. **オリジンの許可**: ページ（`http://127.0.0.1:<analysisPort>`）が、サーバーの `System/PublishingTools`（アップロードと Publish Service Definition）とポータルの共有を直接呼ぶ。統合データ分析が ArcGIS を直接読めている環境なら追加の設定はいらない（ポータルの「組織」→「設定」→「セキュリティ」→「オリジンの許可」を絞っているなら、そのオリジンを足す）
6. **ライセンス**: ArcGIS Server の Standard で動く道具だけを使う（重複を除く・重心は自前）

- 上書きの公開: ArcGIS Enterprise 11.3 の Publish Service Definition には上書きの指定がない（11.5 から）。MIKAGE は同じ名前の Web ツールを上書きするとき、.sd の種類を Replacement にして作る
- 外からの呼び方: `https://<サーバー>/server/rest/services/<フォルダ>/<名前>/GPServer/Run/submitJob` に実行時の値（Web ツールの入力の名前）を渡し、ジョブの終わりを待つ。タブが呼び出し用の PowerShell（Windows 認証でトークン → submitJob → 終わるまで待つ → 件数とメッセージ、失敗なら終了コード 1）を保存するので、タスク スケジューラにはそれを登録する
- この手順を書いた時点で、実物の ArcGIS Enterprise では確かめていないこと: ArcGIS Pro 3.3 のスタンドアロンの Python から CreateGPSDDraft（`MY_HOSTED_SERVICES`）で .sd を作れること、Replacement の .sd で上書きできること、ブラウザからの Publish Service Definition でポータルのアイテムができること、組み立ての中のパス（`etl_pipeline.py` の文字列）がデータストアに置き換わること。最初の試し実行と公開で出たメッセージを送ってもらえれば直す

## うまくいかないとき

| 出たこと | すること |
| --- | --- |
| 「データがサーバーに登録されていない」（公開のとき） | ジオデータベースをフェデレーションしたサーバーのデータストアに登録する（前提 1） |
| `! … の形状が …（表は …）。作り直さない` | 既にあるフィーチャクラスの形状が違う。そのまま使うか、中身を退避して消してから作り直す |
| `! ….… は String(255)（表は TEXT(4000)）。変えない` | 既にある属性が短い・型が違う。長さが足りないと長い値の保存に失敗する。ArcGIS Pro で属性を作り直す（データの移し替えが要る） |
| `! ….… の桁数が足りない: 精度 …・スケール …` | 数値の列の桁が足りず、大きな値の保存が断られる（`ORA-01438`）か、小数が丸まる。[数値の桁数を広げる](#数値の桁数を広げる) |
| 観測記録の保存が「… 件をサーバーが受け付けない［E305］」で、サーバーのログに `ORA-01438`（指定精度より大きな値） | ログメッセージの「MIKAGE」タブに、断られた記録の数値が列の名前つきで大きい順に出る（「送った数値: PIXEL_Y 157587.99・…」）。統合データ分析の「ログ分析」（開発者グループ）なら、全員の分をサーバーのログと並べて見られる。その列の桁数を確かめて広げる（[数値の桁数を広げる](#数値の桁数を広げる)） |
| 属性ルールを足したあと、行の追加だけが断られる（サーバーのログに `ORA-02289`・`ORA-01031` やシーケンス `SEQ_…` の名前） | 公開に使うユーザーに、シーケンスを使う権限がない。`assign_ids.py`（地名は `named_area_ids.py`）をもう一度実行すると付く。手で付けるなら、データ所有者で `GRANT SELECT ON SEQ_HISTORY_ID TO MIKAGE_EDITOR` のように |
| `! シーケンス … を使う権限を付けられない` | 公開に使うユーザーがデータ所有者なら、そのままでよい。違うなら、出ている `GRANT …` をデータ所有者で実行する |
| `! レイヤー番号を固定できない` | 古い ArcGIS Pro。公開はでき、設定ファイルは実際の番号で書くので、そのまま使える |
| 建物の取り込みで `× TBL_…（…）の「…」で止まった: …` | どの表のどの段階で止まったか。.sde ではその回の書き込みは全部取り消してある。`ORA-01031` などは書き込みの権限（`create_tables.py --grant-edit`）、`ORA-00942` は表が見えない（接続のユーザー）。この出力と `--check` の出力を貼って相談する |
| 建物の取り込みで `× TBL_BUILDING_3D（建物の 3D）: 形状が…（マルチパッチのはず…）` | 3D の表が別の形状で作られている。中身を退避して消し、`create_tables.py --tables TBL_BUILDING_3D` で作り直す（台帳・口・紐付けはそのまま入る） |
| 建物の取り込みで `! 3D を入れられなかった建物 …` | 表が 3D の形を断った（はじめのエラーを出す）。その建物は前の 3D のまま。`--check` の「3D を一時のファイル ジオデータベースの表に試しに入れた」が ○ なら形は正しく、.sde 側（権限・形の格納の種類）を確かめる |
| PLATEAU の取り込みが途中の回（「── 68 回目」など）で止まった | その回の書き込みは取り消してあり、前の回までは入っている。エラー（接続・権限・表）を直してから、同じコマンドに `--from 68` を付けて実行する（前の回は読むだけで飛ばす）。`--plateau`・`--mesh` はそのときと同じにする |
| 建物の取り込みで `3D の作り方 shapefile: × 作れない: …` か `! 3D を追加（Append）で入れられない` | どのツールで止まったかが「（関数 の 行目: …）」に出る。`--check` の「形と、取り込むと変わること」の行を全部送ってもらえれば直す。`--method obj` も試せる（3D Analyst が要る場合がある） |
| PLATEAU の取り込みで `ファイルを読めない: ValueError: PLATEAU の建物の gml（udx/bldg/…_bldg_….gml）が見つからない` | zip・フォルダーに建物の gml がないか、`--mesh` のメッシュがない。zip の中の `udx/bldg/` のファイル名（先頭の 8 桁がメッシュ番号）を見る |
| PLATEAU の取り込みで `ファイルを読めない: URLError: …`（`--fetch-plateau`） | ArcGIS Pro の PC からデータカタログ（`api.plateauview.mlit.go.jp`）か配布元（`assets.cms.plateau.reearth.io`）に出られない。プロキシは環境変数 `HTTPS_PROXY` で渡す。出られなければ、ほかの PC で G空間情報センターから zip を落として `--plateau` で読む |
| SAR シミュレーションで「区画のファイルをサーバーに送れなかった…」 | Web ツールの「アップロード」がオフ。Web ツールのプロパティ（Server Manager か Pro で上書き公開）でオンにする |
| SAR シミュレーションで「サーバーの計算の版（…）が MIKAGE（…）と違う」 | [SAR シミュレーションの Web ツール](#sar-シミュレーションの-web-ツールを公開するarcgis-enterprise)を新しい `sar_sim.py` で公開し直す |
| SAR シミュレーションで「区画 … の計算がサーバーで失敗（…）」 | かっこの中がツールのエラー。`ModuleNotFoundError: sar_sim` なら `sar_sim.py` が一緒に公開されていない（手順 1）。`MemoryError` ならサーバーのメモリー（分解能を粗くする） |
| 日次の計算の Web ツールで「材料にない読み込み」 | 呼ぶ側の読み方が MIKAGE と違う（ページの材料なら、ページの不具合）。エラーの詳しい行に、なかった問い合わせのレイヤーと条件が出る |
| 日次の計算の Web ツールで `ModuleNotFoundError: No module named 'mikage_daily'` | `mikage_daily.py` が一緒に公開されていない（手順 1 のフォルダーで 2 から） |
| 空間 ETL で「ArcGIS Pro の Python がない: …」 | 設定ファイルの `spatialEtl.python` のパスを直す（[公開の準備](#空間-etl-の-web-ツールを公開する準備arcgis-enterprise) 1） |
| 空間 ETL で「ArcGIS Pro の Python が答えずに終わった（終了コード …）」 | 続く行が Python のエラー。`No module named 'arcpy'` なら ArcGIS Pro の環境の python.exe でない。ライセンスのエラーなら ArcGIS Pro を一度起動してサインインする |
| 空間 ETL の .sd 作りで「サーバーに登録されていないデータがある…」 | かっこの中の場所（接続・フォルダ）をサーバーのデータストアに登録し、設定ファイルにも同じパスを書く（[公開の準備](#空間-etl-の-web-ツールを公開する準備arcgis-enterprise) 2） |
| 設定ファイルに書かれない項目がある | そのテーブルを公開していない（`--skip` など）。出力の「サービスにないテーブル」を見る |
| `× TBL_…: 属性 … を足せない（スキーマのロックが取れない）: ERROR 000464 …`（「変えられなかった表」） | その表を使っているものがある。いちばん確実なのは、実行のあいだ MIKAGE のサービスを止めること（[属性を足す](#属性を足すポリゴンにする)の手順）。サービスを止めずに足すなら、Server Manager でサービスの「パラメーター」の Lock Database Schema を外す。これは専用インスタンスのサービスだけでできる（共有インスタンスのサービスは外せない）。上書き公開で既定（ロックする）に戻ることがあるので、公開のあとに確かめる。サービスでなければ、ArcGIS Pro の地図・属性テーブル・別のサービスがその表を使っている。誰がつかんでいるかは、sde の管理者で接続した `.sde` を右クリック →「管理」→「ジオデータベースの管理」の「ロック」で見られる |
| `× TBL_…: 属性 … を足せない: …`（ロック以外） | 出たエラーの番号で調べる。多いのは、データ所有者でないユーザーで接続している（`--workspace` は表を持つユーザーの `.sde`） |

テーブル・属性の定義を変えたら（プラグインに機能を足したときなど）、`tools/arcgis/mikage_schema.py` を直し、`python3 scripts/sync_tables.py` を実行する。[テーブル定義](admin/esri-tables.md)の表などが書き直されるので、「（ここに書く）」の所に中身を書く。`mikage/tests/test_sync_tables.py`・`test_arcgis_tools.py` が食い違いを見つける。
