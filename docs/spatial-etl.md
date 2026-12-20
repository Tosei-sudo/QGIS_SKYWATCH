# 空間 ETL: 組み立ての JSON と MIKAGE の窓口

統合データ分析のタブ「空間 ETL」で組み立て、MIKAGE 経由で試し実行し、ブラウザから ArcGIS Enterprise の Web ツールとして公開する仕組み（2026-12-20、設計の文書 https://claude.ai/artifact/Q1GHPoetcxvF62RH1tVtRF）。ここは画面（mikage-analysis）と MIKAGE・実行部の取り決め。

- 実行部: `mikage/core/spatial_etl.py`（ArcPy と標準ライブラリだけ。QGIS なし）。MIKAGE は設定ファイル `spatialEtl.python` の ArcGIS Pro の Python でこのファイルを動かす。公開した Web ツールにも同じファイルが入る
- MIKAGE から動かせるのは **試し実行だけ**（tsudo 2026-12-20 の確認カード「試しだけ」）: 読む部品は 500 行まで、書く部品は書かずに「書く見込み」を返す。全件を読んで書くのは公開した Web ツールだけ
- 公開（.sd のアップロード・公開・共有）はブラウザがポータルのトークンで直接行う。MIKAGE は .sd を作るところまで。.sd 作りは、同じ組み立てがこの MIKAGE で試し実行に成功したあとだけ受け付ける

## 組み立ての JSON（版 1）

```json
{
  "format": "mikage-spatial-etl", "version": 1,
  "name": "最近の観測と地域", "description": "…",
  "params": [
    {"name": "基準日時", "type": "date", "default": ""},
    {"name": "日数", "type": "number", "default": 7, "key": "days"}
  ],
  "nodes": [
    {"id": "obs", "kind": "read", "label": "観測記録", "pos": {"x": 40, "y": 80},
     "source": {"type": "sde", "connection": "本番", "name": "MIKAGE.TBL_OBSERVATION"}},
    {"id": "recent", "kind": "filter", "inputs": {"in": "obs"}, "where": "OBSERVED_AT >= {基準日時-日数d}"},
    {"id": "out", "kind": "write", "inputs": {"in": "recent"},
     "target": {"type": "sde", "connection": "本番", "name": "TBL_RECENT_OBS"}, "mode": "replace"}
  ]
}
```

- `params`（実行時の値）: `name`（空白・`{}`・`+`・`-` を含まない）、`type` は `date`・`number`・`text`・`choice`（`choices` が要る）、`default`（日時の空は「実行した時刻」）、`label`（Web ツールの入力の表示名。既定は name）、`key`（Web ツールの入力の名前。英数字と `_`、先頭は英字。なければ name が英数字ならそれ、でなければ `param1`…）
- `nodes`: `id`（組み立ての中で一意）、`kind`、`label`（メッセージに出る名前。既定は種類の名前）、`pos`（画面だけが使う）、`inputs`（口 → 部品の id、`merge` の `in` は id の並び）と種類ごとの設定
- 接続（.sde）とフォルダは設定ファイル `spatialEtl` の名前で指す（パスは書かない）。MIKAGE が名前をパスにして実行部へ渡し、Web ツールにはパスを書き込む

### 部品

| kind | 口 | 設定 | 動かすもの |
|---|---|---|---|
| `read` | なし | `source`: `{"type":"sde","connection","name"}`（`OWNER.TABLE`・`データセット/フィーチャクラス`）／`{"type":"file","folder","path","layer"?,"geometry"?}`（フォルダの中の相対パス。`.gdb` は `layer`、`.xlsx` は `layer` にシート、`.geojson` は `geometry` に POINT・MULTIPOINT・POLYLINE・POLYGON）／`{"type":"service","url"}`（`…/FeatureServer/0`。Pro のサインインで読む）。`source.where`（任意） | Export Features／Export Table、試しは先頭から行数まで |
| `filter` | `in` | `where`（SQL。`{…}` を差し込む） | Export（where） |
| `fields` | `in` | `fields`: `[{"name","as"?,"type"?,"length"?,"alias"?}]`（残す列と並び） | Field Mappings |
| `calc` | `in` | `field`、`type`（TEXT・LONG・SHORT・DOUBLE・FLOAT・DATE・BIGINTEGER）、`expression`（Arcade） | Calculate Field（ARCADE） |
| `xy` | `in` | `x`、`y`、`z`?、`wkid`（既定 4326） | XY Table To Point |
| `project` | `in` | `wkid` | Export（outputCoordinateSystem） |
| `buffer` | `in` | `distance`（数か `{名前}`）、`unit`（Meters・Kilometers・NauticalMiles・Feet・Miles）、`dissolve`? | Pairwise Buffer |
| `centroid` | `in` | `inside`（既定 true: 形の内側の点） | カーソル（Feature To Point は Advanced） |
| `dissolve` | `in` | `fields`、`stats`: `[{"field","stat"}]` | Pairwise Dissolve |
| `clip` | `in`・`clip` | なし | Pairwise Clip |
| `dedupe` | `in` | `fields`（同じとみなす列。`SHAPE` で形も） | カーソル（Delete Identical は Advanced） |
| `stats` | `in` | `groupBy`、`stats`（stat は COUNT・SUM・MEAN・MIN・MAX・FIRST・LAST・RANGE・STD・MEDIAN・UNIQUE） | Statistics（列は `SUM_列`・`FREQUENCY`） |
| `merge` | `in`（2 つ以上） | なし（形の種類が同じもの） | Merge |
| `join` | `target`・`join` | `targetKey`、`joinKey`、`fields`: `[{"name","as"?}]`、`mode`（one・many）、`keepAll`（既定 true） | カーソル |
| `spatialjoin` | `target`・`join` | `relation`（intersects・within・contains・near・closest）、`distance`・`unit`（near は必須）、`mode`（one・many）、`keepAll`、`fields`: `[{"name","as"?,"stat"?}]`（1 対 1 のまとめ方 FIRST・LAST・SUM・MEAN・MIN・MAX・COUNT・JOIN・MEDIAN・STD・RANGE。JOIN は `delimiter`、既定「、」）、`count`（Join_Count を残す、既定 true）、`distanceField`（closest の距離の列） | Spatial Join |
| `write` | `in` | `target`: `{"type":"sde","connection","name"}`／`{"type":"file","folder","format","name","layer"?}`（format は gdb・shp・csv・xlsx・geojson。gdb は `layer`）／`{"type":"result","format"}`（csv・xlsx・geojson。Web ツールの出力ファイル）。`mode`（replace 入れ替え・append 追加・upsert キーで更新。SDE と gdb）、`key`（upsert） | 編集のセッション 1 つで削除・追加・更新（ない表は作る）。ファイルは横に書いてから置き換える |

- 書く部品は、ほかの部品が全部終わってから動く。1 つの書き込み先は 1 つの編集の中で書き、途中で失敗したら元のまま（書き込み先が 2 つあれば、先に終わったほうは残る）
- 列が書き込み先と合わないとき: 同じ名前の列だけ入れる。答えの `matched`・`missing`（書き込み先にあって入力にない）・`dropped`（入力にあって書き込み先にない）で見せる

### 差し込み `{…}`

- `{名前}`: 実行時の値。`{日時の名前-7d}`・`{日時の名前+12h}`・`{日時の名前-30m}`・`{日時の名前-数の名前d}` で足し引き。`{now}` は実行した時刻
- 入れ方は置き場所で決まる: 条件（`where`・`source.where`）は SQL の値（日時は `TIMESTAMP 'YYYY-MM-DD HH:MM:SS'`、文字は `'…'`）、式（`calc.expression`）は Arcade（`Date(…)`・`"…"`）、表・ファイルの名前は `20261220_0900`、距離は数

### 問題（`check`）

`[{"node": id|null, "message": "…", "level": "error"|"warn"}]`。error はどの実行も止める。warn（どこにもつながっていない部品・書く部品がない）は試し実行なら動き、.sd 作りでは止まる。

## 試し実行の答え

```json
{"ok": true, "mode": "try", "seconds": 12.3, "values": {"基準日時": "2026-12-20 09:00:00", "日数": 7},
 "messages": [], "results": [],
 "nodes": {
   "obs": {"label": "観測記録", "kind": "read", "count": 500, "limited": 500, "seconds": 1.2,
           "fields": [{"name": "OBS_ID", "type": "String", "alias": "観測 ID", "length": 50}],
           "geometry": "Point", "wkid": 4326,
           "rows": [{"OBS_ID": "A1"}], "features": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"_row": 0}, "geometry": {"type": "Point", "coordinates": [139.7, 35.6]}}]}},
   "out": {"label": "書く", "kind": "write", "count": 120, "written": false, "plan": "中身を入れ替える",
           "target": "…\\owner.sde\\TBL_RECENT_OBS", "matched": ["OBS_ID"], "missing": [], "dropped": ["COUNT_N"]}
 }}
```

- `rows`・`features` は部品ごとに先頭 50 行（`features` は WGS 84、`properties._row` が `rows` の番号）。文字は 200 字まで
- 部品ごとに、あれば `where`（差し込んだ条件）・`dropped`（重複で除いた行の数）・`matched`（結ぶ相手のキーの数）
- 失敗: `"ok": false`、`"failed": 部品の id`、その部品の `"error"`、`messages` に「<部品> で止まった: <理由>」。組み立ての問題で始まらなかったときは `problems`

## MIKAGE の窓口（`/<token>/mikage/etl/<what>`）

統合データ分析のサーバー（core/analysis_server.py）の窓口。中身は core/spatial_etl_jobs.py。Pro の Python は 1 度に 1 つ（動いているあいだの新しい依頼は 409）。

| what | 送るもの | 答え |
|---|---|---|
| GET `places` | | `{"ready": bool, "why": "…"（使えない理由）, "places": [{"name","kind":"sde"|"folder"}], "tryLimit": 500, "portal": "https://…/portal"|"", "portalWhy": "…"}` |
| POST `portal` | `{"renew"?}` | `{"portal", "user", "token", "expires"（ms）, "why"}`: 公開先のポータルと、ページ用のトークン（下） |
| POST `check` | `{"pipeline"}` | `{"problems": [...]}`（Pro なしですぐ） |
| POST `describe` | `{"place", "path"?}`（中の一覧）／`{"source"}`（読む部品の列・件数・形） | `{"job": id}` → 答えは `{"items": [{"name","kind": "features"|"table"|"gdb"|"folder"|"file","geometry"?}]}`／`{"fields","count","geometry","wkid"}` |
| POST `try` | `{"pipeline", "values"?, "limit"?}` | `{"job": id}` → 答えは上の試し実行の答え |
| POST `stage` | `{"pipeline", "service": {"name","folder"?,"summary"?,"tags"?,"sync"?,"overwrite"?,"maxUsageTime"?,"maxInstances"?}}` | `{"job": id}` → 答えは `{"name","warnings":[…],"size"}`。試し実行が通っていない組み立ては 409 |
| GET `job?id=` | | `{"id","what","state": "running"|"done"|"failed"|"cancelled","seconds","progress": [{"node","label","state","count"?}],"answer"?,"error"?}` |
| POST `cancel` | `{"id"}` | `{"cancelled": bool}` |
| GET `sd?id=` | | 終わった `stage` の .sd（`application/octet-stream`） |

- 断るときの答えは `{"error": {"code", "message"}}`（ほかの窓口と同じ。組み立ての問題なら 400 で `problems` も）。実行が失敗したときは `job` の `"state": "failed"` と `"error": "理由"`
- 同じ組み立て: `nodes[].pos` を除いた JSON が同じもの
- 公開先のポータル: 設定ファイル `spatialEtl.portal`、なければ `signIn` のポータル（1 つだけのとき）。決まらなければ `portal` が空で `portalWhy`（`portal` の答えは `why`）。ArcGIS Pro も同じポータルにサインインしておく（.sd はそのポータル向けに作る）
- `portal` のトークン: `signIn` が `iwa` ならページのオリジンに結び付けたページ用のトークン（`mikage/token` と同じ作り）と、ポータルの利用者名。`none` や `signIn` にないポータルは `token` が空で `why` も空（トークンなしで直接）。`saml` など MIKAGE が出せないときは `token` が空で `why` に理由（ページでサインインする）。`renew`: ページのトークンが断られた
- ブラウザのテスト: `python3 -m mikage.core.analysis_server … --etl-fake` で、Pro の代わりに偽の ArcPy（mikage/tests/fake_arcpy_etl.py の見本のデータを設定の各接続に置く: `TBL_OBSERVATION`・`TBL_AREA`・`TBL_KIND`・`TBL_OUT`）で動く。`portal` は設定の値のまま、トークンは `etl-fake`（利用者も `etl-fake`）
- 設定ファイル: `"spatialEtl": {"python": "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\envs\\arcgispro-py3\\python.exe", "connections": {"本番": "\\\\gisfs\\etl\\owner.sde"}, "folders": {"共有": "\\\\gisfs\\etl\\data"}, "portal": "https://gis.example.co.jp/portal", "tryLimit": 500, "timeoutMinutes": 30}`。ページの設定（`mikage/config`）の `etl` が true なら使える

## Web ツール

- ツールボックス `MikageEtl.pyt`（タスクの名前 `Run`）、横に `spatial_etl.py`（実行部）と `etl_pipeline.py`（組み立て。パスを書き込んだもの）
- 入力: 実行時の値ごとに `key` の名前（日時は GPDate、数は GPDouble、ほかは GPString、選択肢は値の一覧）。出力: `report`（`{"ok","seconds","messages","failed"}` の JSON の文字）と「結果として返す」部品ごとの `r1`・`r2`…（ファイル）
- サービス名は組み立ての名前の英数字（なければ `MikageEtl`）。公開の窓で直せる
