# 観測記録の取り込みファイル（外部判読）

ほかの判読システムの観測結果を、MIKAGE の画面を使わずに観測記録（[`TBL_OBSERVATION`](../admin/esri-tables.md#tbl_observation観測記録)）へ流し込むときのファイルの形と、取り込みの動かし方（2026-12-03 追加。tsudo「観測結果について、外部からの情報を取り込みたい…裏から流し込む感じになる」「CSVで受け取るのが多いので、そこのパース処理や、分類との紐付けはこちらで用意するので、規定形式で流し込めるAPIをあれば…」。設計は [Claude Doc の設計方針](https://claude.ai/artifact/9fjHsYjKNDpnpieMQkCnf5)）。

CSV の読み取りと分類への対応付けは外部側で行い、このページの形の JSON にして渡す。MIKAGE はその JSON を点検し、記録 ID・対象物の続き・分類 ID・出どころを決めて書く。QGIS も MIKAGE の画面も要らない（QGIS の Python で動く）。

| ファイル | 中身 |
| --- | --- |
| [`mikage/resources/schemas/observation-import.schema.json`](../../mikage/resources/schemas/observation-import.schema.json) | JSON Schema（draft 2020-12）。取り込みの前に MIKAGE もこのファイルで点検する |
| [`sample.json`](sample.json) | 見本（画像つき・数量つき・画像なしの消失の 3 件） |
| `mikage/import_observations.py`（プラグインのフォルダ） | 取り込みのコマンドと関数（中身は `mikage/core/observation_import_job.py`・`mikage/core/obs/external_import.py`） |
| [`python.md`](python.md) | Python から関数で呼ぶときの詳しい説明（引数・サインイン・戻り値・うまくいかないとき） |
| [`example_from_csv.py`](example_from_csv.py)・[`example.csv`](example.csv) | 例: 外部の CSV を規定形式に直して関数で取り込むスクリプト |

## 形

```json
{
  "format": "mikage-observations",
  "version": 1,
  "system": "判読システムA",
  "defaults": { "confidence": "推定" },
  "records": [
    {
      "id": "A-20261203-0001",
      "time": "2026-12-03T09:12:00+09:00",
      "lon": 139.6512, "lat": 35.2931,
      "kind": "船舶 > 艦艇 > 護衛艦",
      "name": "かが",
      "thing": "A-TRK-0042",
      "activity": "停泊",
      "length": 248,
      "image": { "id": "SCENE-778", "name": "SCENE-778", "satellite": "WV03" }
    }
  ]
}
```

1 ファイルに 1 システムの記録を 10,000 件まで。かっこ内は文字数の上限（既定のテーブル定義の長さ）。

| キー | 必須 | 入る列 | 中身 |
| --- | --- | --- | --- |
| `system` | ○ | `AI_LAYER`・`OBSERVER`（既定） | 外部システムの名前（255）。`id`・`thing` の名前空間にもなる。**決めたら変えない**（変えると別のシステムの記録として入り直す） |
| `id` | ○ | `OBS_ID`（作る）・`AI_RESULT_ID` | 外部システムでの記録の ID（64）。1 ファイルに同じ `id` は 1 件 |
| `time` | ○ | `IMAGE_TIME` | 観測日時。画像があればその撮像日時。ISO 8601 で時差まで書く（`2026-12-03T09:12:00+09:00`・`2026-12-03T00:12:00Z`） |
| `lon`・`lat` | ○ | 点 | WGS 84 の経度・緯度 |
| `kind` か `classId` | どちらか ○ | `KIND`・`CLASS_ID` | 分類体系の分類のパス（1000。大分類から ` > ` でつなぐ）か分類 ID（64。[`TBL_TAXONOMY`](../admin/esri-tables.md#tbl_taxonomy分類体系) の `CLASS_ID`）。両方書くときは同じ分類 |
| `name` | | `OBJECT_NAME`・`MEMBER_ID` | 対象物の名前（255。艦名・機番など）。既知の個体の名前か別名なら個体 ID も入る |
| `thing` | | `OBJECT_ID`（作る） | 外部システムでの対象物の ID（255。同じ対象物を追う ID） |
| `objectId` | | `OBJECT_ID` | MIKAGE の対象物 ID（`OBJ-…`）が分かっていればそれ（64） |
| `present` | | `PRESENT` | 在不在。`true`（既定）は在、`false` は消失（活動・数量は入らない） |
| `activity` | | `ACTIVITY` | 活動（255） |
| `confidence` | | `CONFIDENCE` | 確度（64）。保存先の確度の段階（既定は確定・推定・不明）のどれか |
| `quantity` | | `QUANTITY` | 数量（1 以上の整数。1 は書かないのと同じ） |
| `length`・`width` | | `LENGTH_M`・`WIDTH_M` | 長さ・幅（m、0 より大きい） |
| `heading` | | `HEADING` | 向き（度、北から時計回り、0〜360） |
| `note` | | `NOTE` | 備考（4000） |
| `recordedBy` | | `OBSERVER`・`UPDATED_BY` | 記録者（255）。省くと `system` |
| `image` | | `IMAGE_ID`・`IMAGE_NAME`・`SATELLITE` | 画像があるとき `{ "id", "name", "satellite" }`（各 255、`id` は必須、`name` を省くと `id`）。MIKAGE の画像カタログにない画像でもよい |

- `defaults` には、各記録に書いていない項目の値を書ける（`present`・`activity`・`confidence`・`quantity`・`length`・`width`・`heading`・`note`・`recordedBy`・`image`）。記録に `null` を書くと、その項目は空（`defaults` も使わない）
- 任意の項目を書かないと空になる（送り直したときも、書かなかった項目は空で上書きする）
- 可動部・不可（雲などで見えなかった記録）・不可範囲は、この版では受けない
- エディター（VS Code など）で補完させるときは、ファイルの頭に `"$schema": "<スキーマへのパス>"` を書く（MIKAGE は読まない）

## 取り込みの決まり

同じファイルを何度送っても結果が同じになるように、ID はすべて外部の ID から決まる。

- **記録 ID**: `OBS_ID` は `system` と `id` から決まる UUID（v5）。送り直しても同じ記録になる
- **送り直し**（tsudo「仮にきたことを考えて、上書きの方針で」）: 既にある記録は送った中身で上書きし「更新」（中身が同じなら書かずに「変更なし」）。MIKAGE で人が直した記録（更新者名が記録者と違う）と削除された記録は上書きせず「人が変更」「削除済み」。取り込みの間にほかの人が直した記録も上書きしない
- **途中で止まったとき**: サーバーに届かず途中まで入っても、同じファイルを送り直せば入ったものは「変更なし」になり、残りだけが入る
- **対象物の続き**（`OBJECT_ID`）は上から最初に当たるもの
  1. `objectId` があればそれ（MIKAGE の対象物に直接つなぐ）
  2. `thing` があれば、`system` と `thing` から決まる対象物 ID（`OBJ-` で始まる。同じ外部の対象物は毎回同じ対象物になる）
  3. `name` が既知の個体（分類に「個体名の呼称」があり、名前か別名が個体と同じ）なら、その個体のいちばん新しい対象物（観測記録の一括取り込みと同じ）。まだ記録がなければ、ファイルの中の同じ個体は 1 つの対象物
  4. どれもなければ記録ごとに新しい対象物。既にある記録を送り直したときは、`objectId`・`thing` がなければその対象物のまま
- **対象物の名前**: `name`、なければその対象物の最新の名前、なければ分類の名前（「船舶 > 貨物船」なら「貨物船」）
- **分類**: 分類体系（保存先の分類の表 `taxonomyTable`、なければ設定ファイルの分類）にない `kind`・`classId` はエラー（自由な種別は入れない）。分類 ID・個体 ID は、分類の表が `CLASS_ID` を持つときにプラグインが保存するときと同じ決め方で入る
- **画像のない記録**: `IMAGE_ID`・`IMAGE_NAME` は空、`IMAGE_TIME` に観測日時。画像を開いたときの前後の時刻の記録（地図と「前後の画像の対象物」）、記録の検索、対象物の記録、書き出し、通報の抽出、ダッシュボードに出る。画像ごとの一覧（「この画像 n 件」）には出ない
- **出どころ**: `SOURCE` は「外部判読」、`AI_LAYER` は `system`、`AI_RESULT_ID` は `id`。観測記録の一覧の「出どころ」に「外部判読」、詳しくは「外部判読（判読システムA #A-20261203-0001）」と出る。AI の結果としては扱わない（AI 結果の取り込み済みの印などに使わない）。保存先に出どころの列がなければ、出どころは入らない（結果の「注意」に出る）
- **記録者・日時**: `OBSERVER`・`UPDATED_BY` は `recordedBy`（既定は `system`）。`CREATED_AT`・`UPDATED_AT` は取り込んだ日時（送り直しの更新では `CREATED_AT` はそのまま）
- **そのほかの列**: 作成者・更新者の 4 列（[`editTracking`](../admin/operations.md#作成者更新者の記録edittracking)）は実行するアカウントか `--editor` の名前。地名の `NAMED_AREA_OBJECTID` は属性ルールで入る。建物台帳（`buildings`）があり、保存先に `BUILDING_ID` があれば、点を含む建物の ID（解体済みは除く）。建物台帳を読めないときは入れない（既にある記録の建物 ID はそのまま）
- **エラー**: 1 件ずつ判定し、エラーの記録だけを飛ばして残りは入れる。保存のときの「注目の記録」の知らせは出ない（画面で保存した人にだけ出る仕組みのため）。通報の「抽出」にはほかの記録と同じく出る

## 動かし方

### コマンド（タスクスケジューラ）

```bat
"C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat" ^
    "%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\mikage\import_observations.py" ^
    --config "\\fileserver\gis\mikage\config.json" --inbox "\\fileserver\gis\mikage\inbox"
```

- `--inbox フォルダ`: フォルダの `*.json` を名前の順に取り込む。済んだファイルは `done\`、JSON として読めない・形が違うファイルは `error\` へ移し、その横に結果 `〈名前〉.result.json` を書く（同じ名前があれば `〈名前〉-2.json`）。サーバーに届かなかったファイル・ほかのプログラムが開いていて移せないファイルは受け口に残し、次の回にもう一度（取り込み済みの分は「変更なし」）。書いてから 5 秒たっていないファイルは次の回（外部側は別の名前で書いてから `.json` に名前を変えると確実）
- `--file JSON`: 1 ファイルだけ。結果はその横に `〈名前〉.result.json`
- `--dry-run`: 書かずに判定だけ（試行）。`--inbox` のファイルは移さず、結果だけ横に書く
- `--store ラベル`: 保存先（`observationStores` の `label`）。省略時は最初の保存先
- サインイン・ロック・ログ・時間の上限・監査ログ・`--editor`・`--ca-file`・`--folder`・`--keep-days`・`--quiet` は定期照合と同じ（[定期照合（タスクスケジューラ）](../features/requests.md#定期照合タスクスケジューラ)）。`--user` と環境変数 `MIKAGE_PASSWORD`、または `--credential`（Windows の資格情報マネージャー）。ログ・ロック・監査ログの控えは `%LOCALAPPDATA%\MIKAGE\import_observations`
- 多重起動しない（前の回が動いていれば何もせずに終わる）。1 回の上限は `--time-limit`（既定 15 分）で、過ぎたら残りのファイルは次の回
- 終了コード: 0 すべて入った（変更なし・人が変更・削除済みも含む。取り込むファイルなしも 0）、1 エラーの記録があった、2 読めないファイルがあった・保存先に届かなかった・設定やオプションの誤り
- タスクスケジューラで 5 分ごとに `--inbox` を回す想定

### 関数（Python から）

外部側の変換を Python で書くなら、ファイルを置かずに関数で渡せる。詳しくは [python.md](python.md)（引数・サインイン・戻り値・うまくいかないとき）、動く例は [`example_from_csv.py`](example_from_csv.py)。

```python
import os, sys
sys.path.insert(0, os.path.expandvars(r"%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins"))
from mikage.import_observations import import_observations

result = import_observations(
    {"format": "mikage-observations", "version": 1, "system": "判読システムA", "records": [...]},  # 辞書、JSON の文字列、またはファイルのパス
    r"\\fileserver\gis\mikage\config.json",        # 設定ファイル（パスか URL。省略するとプラグインの config.json）
    save=True,                                          # False は試行
)
print(result.text())          # 新規 3・更新 1・変更なし 2・エラー 1（…）
result.as_json()              # 結果ファイルと同じ中身（辞書）
```

キーワード引数: `store`（保存先のラベル）、`user`・`password`・`credential`（サインイン。省略すると設定ファイルの `signIn`）、`editor`、`ca_file`、`name`。設定ファイルや保存先が使えないときは `UsageError` を出す。サーバーに届かないときは例外にせず、結果の `stopped` で返す（同じデータを後で送り直す）。書き込みは監査ログ（`auditLog`）に残る。

## 結果ファイル（`〈名前〉.result.json`）

```json
{
 "format": "mikage-observations-result", "version": 1,
 "file": "a.json", "system": "判読システムA", "store": "共有", "dryRun": false,
 "time": "2026-12-03T20:15:04+09:00", "ok": false, "stopped": false,
 "counts": { "new": 1, "updated": 0, "unchanged": 0, "changedByPerson": 0, "deleted": 0, "error": 1 },
 "problems": [], "notes": [],
 "records": [
  { "index": 1, "id": "A-1", "result": "new", "label": "新規", "obsId": "…", "objectId": "OBJ-…", "objectName": "かが", "reason": "", "warnings": [] },
  { "index": 2, "id": "A-2", "result": "error", "label": "エラー", "obsId": "", "objectId": "", "objectName": "", "reason": "分類体系にない種別「船舶 > 潜水艦」", "warnings": [] }
 ]
}
```

- `result`: `new`（新規）・`updated`（更新。`changed` に変わった項目）・`unchanged`（変更なし）・`changedByPerson`（人が変更。上書きしない）・`deleted`（削除済み。上書きしない）・`error`（エラー。`reason` に理由）
- `problems`: ファイル全体を取り込めなかった理由（形が違う・保存先を読めない）。`stopped` が `true` なら、サーバーに届かず途中で止まった（送り直すと残りが入る）
- `notes`: 全体の注意（建物台帳を読めない・出どころの列がないなど）
- `ok`: エラーも全体の問題もなく、止まっていない

## スキーマを変えたら

`mikage/tests/test_observation_import.py` が、見本がスキーマに合うこと、取り込みの決まり（ID・送り直し・対象物の続き・分類・出どころ・建物）、コマンドの受け口の扱い、CSV の例（`example_from_csv.py`）が動くことを確かめる。
