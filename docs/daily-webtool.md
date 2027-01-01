# 日次の計算の Web ツール: 材料と結果の取り決め

撮像計画ファイル出力の「計算」（その日の候補を枠に詰める）を、ArcGIS Enterprise 11.3 の Web ツール「日次の計算」でも行えるようにする試し（2026-12-20、設計の文書 https://claude.ai/artifact/MeHW1pDnSZ4wQtCodQ77JB）。ここは、MIKAGE・統合データ分析のページ（mikage-analysis）・Web ツールの取り決め。

- **呼ぶ側が読んで送る**（tsudo 2026-12-20「ブラウザとMIKAGEから呼べるのが大事で、必要なデータはそこから送り込むのが安全」）: 台帳・出力履歴・撮像の範囲・年間上限・衛星・障害情報・雲量予報は、呼ぶ側（MIKAGE かページ）が自分のサインインで読み、「材料」にして送る。Web ツールは何も読まず、何も書かず、どこにもサインインしない（ArcGIS Server のアカウントの権限もいらない）
- **書くのは MIKAGE だけ**（同「出力ファイルも受け取ったMIKAGEは直接、ブラウザ側はMIKAGEに書き込み依頼」）: Web ツールはファイルの中身と出力履歴・撮像の範囲・繰り上げの行を返し、MIKAGE がフォルダに書いて表に保存する。ページは MIKAGE の入力の窓口に書き出しを頼む
- 計算は MIKAGE そのもの: Web ツールには MIKAGE の core がそのまま入る（`mikage_daily.py`）。同じ材料なら、MIKAGE の手元の計算とツールの計算は同じ答えになる（`mikage/tests/test_day_material.py` が練習モードのサンプルで、候補・ファイル・行が同じかを確かめる）
- 公開のしかた: [ArcGIS 側の準備](arcgis-setup.md#日次の計算の-web-ツールを公開するarcgis-enterprise)

| 場所 | 中身 |
|---|---|
| `mikage/core/request/day_material.py` | 材料を作る（`read_material`: 読んだ答えを記録する `Recorder`）、材料で読み直す（`gather_material`: `Replay`）、.zip |
| `mikage/core/request/day_tool.py` | 材料 → 結果（`compute`・`serve`）、Web ツールのファイル（`toolbox_files`）、コマンド |
| `mikage/core/request/day_view.py` | 部品の表示（`view_of`）と手の変更（`apply_change`）。部品とツールが同じものを使う |
| `mikage/core/request/daily_material.schema.json` | 材料の JSON Schema（版 1） |
| `mikage/core/request/day_sample.py` | 練習モードのサンプルの材料（Pro での最初の実行とテスト）、模擬の Web ツール（`register_daily`） |
| `mikage/core/daily_service.py` | 設定ファイルの `dailyService` |
| `mikage/core/request/day_remote.py` | MIKAGE から Web ツールを呼ぶ（材料を送る・ジョブ・結果・アップロードの削除） |
| `mikage/core/dash_inputs/plan_files.py` | 部品「撮像計画ファイル出力」の窓口。`dailyService` が `server` なら Web ツールで計算する |

## Web ツールの入力と出力

タスク `DailyPlan`（非同期）。

| 名前 | 種類 | 中身 |
|---|---|---|
| `material` | ファイル（必須） | 材料の .zip（中に `material.json`）か JSON。アップロード（`…/GPServer/uploads/upload`）して `{"itemID": "…"}` で渡す |
| `changes` | 文字列（任意） | 手の変更の JSON の配列。部品の「採用・見送りの変更」（`/plan_files/change`）の中身と同じ: `{"op": "take" \| "hold", "keys": [...], "before"?: key, "last"?: true}`・`{"op": "move", "keys", "before"?}`・`{"op": "boost", "keys", "on"}`・`{"op": "reset"}`・`{"op": "system", "system"}`・`{"op": "optimize", "plan"?}`（最適化。`plan` は `view.improve.kept` をそのまま。あれば探し直さずにその案を当てる）・`{"op": "unoptimize"}`（最適化前の案に戻す）。この順に当てる。最適化した案では、`move` は断り、`take` の場所は使わない |
| `write` | 文字列（任意） | 書き出しのとき `{"run": ミリ秒, "failed"?: {ファイル名: 理由}}`。`run` は書き出しの時刻（ファイル名と出力履歴に入る）。`failed` は MIKAGE が書けなかったファイル（その依頼は見送りの行になる。ドックと同じ） |
| `result` | 文字列（出力） | 結果の JSON |

ツールは前の呼び出しを覚えない。手の変更のたびに、同じ材料（アップロードした itemID を使い回す）と、それまでの手の変更を全部送る。最適化は、終わったら見つけた案を `plan` に入れて覚える（`day_view.remembered`）。次の変更で探し直さず、同じ案になる。

## 結果（版 2）

```json
{
  "kind": "mikage-daily-result", "version": 2, "mikage": "1.x.x",
  "material": "3f2a…（材料の JSON の SHA-256 の先頭 16 桁）",
  "view": {"day": "2026-12-21", "store": "…", "target": "", "text": "2026-12-21: 候補 14 件・採用 9 件…", "counts": {…},
           "rooms": [...], "quota": [...], "low": false, "cards": [...], "shown": 9, "total": 14, "folders": [], "stamp": "9c1d…",
           "improve": {"stage": "最適化済み", "text": "最適化: 採用 54 → 61 件（…）", "names": "入った: …", "kept": {"shots": [...], …}}},
  "misses": [],
  "write": {"run": 1797728400000, "target": null, "taken": 9, "others": [], "failures": {},
            "files": [{"system", "fileName", "text", "count", "errors", "warnings", "part", "parts", "ids", "links"}],
            "rows": {"runId", "history": [...], "shots": [...], "boosts": [[objectId, {...}]], "done": [[objectId, {...}]]}}
}
```

- `view` は部品「撮像計画ファイル出力」の表示と同じ（`/plan_files/run` の答え）。`stamp` は計画の印（候補の採否・順・システム・衛星・時刻・枚数・まとめ・繰り上げ・手の変更から作る 16 桁）。ページが MIKAGE に書き出しを頼むときは、見ていた計画の印を添える。MIKAGE は読み直して計算し直し、印が同じときだけ書く
- `view.improve` は最適化の様子。`stage` はボタンの言葉（最適化・最適化済み・最適化し直す。`""` は最適化できる依頼がない）、`text` は計算の案との差、`kept` は見つけた案（最適化していなければ `null`）
- 版 2（2027-01-01）で最適化を足した。版 1 のツールの答えは使わない（MIKAGE もページも、公開し直すまでこの PC で計算する）
- `misses` は材料になかった読み込み（ページの材料の読み方が MIKAGE と違う）。なかったものは、サーバーを読めなかったときと同じに扱う（年間上限なしで計算、などと `text` に出る）。台帳などなくては計算できないものがないと、ツールはエラー「材料にない読み込み」で終わる
- `write.files` は書き出すシステムのファイル（`target` があればそのシステムだけ）。`errors` があるシステムは書かない（スキーマに合わないなど）。`text` は文字列のまま。MIKAGE がシステムの文字コード（`encoding`）にして書く
- `write.rows` は MIKAGE が保存する行（出力履歴 `HistoryRow`・撮像の範囲 `ShotRow` の項目そのまま、依頼の繰り上げ、期限切れの行の片付け）。全部のファイルを書けたときのもの。書けなかったファイルがあれば、`write.failed` にそれを入れてもう一度呼ぶ
- `write.others` はほかのシステムに出した依頼（書く直前に MIKAGE が出力履歴と比べる。変わっていれば「再計算」）
- `write.taken` は書き出すシステムの採用の数（すでに出した依頼などは数えない）。0 なら MIKAGE は「書き出す採用の依頼なし」
- `write.gone` は計算した時刻（材料の `now`）から書き出しの時刻（`run`）までに撮像時刻が過ぎた依頼の名前。空でなければ MIKAGE は書かずに「再計算」と知らせる
- `write.rows.gone` は、すでに書き出し済みで撮像時刻を過ぎた行（置き換えて書き出しても残す行の `[依頼 ID, 回, 分担, システム]`）

## 材料（版 1）

JSON Schema: `mikage/core/request/daily_material.schema.json`。ツールは形が違う材料を「材料の形が違う」で断る。

| キー | 中身 |
|---|---|
| `kind`・`version` | `"mikage-daily-material"`・`1` |
| `made` | `{"by": "MIKAGE" \| "ページ" \| "サンプル", "mikage": 版, "at": ミリ秒}` |
| `day`・`now` | 計算する日（日本時間の `YYYY-MM-DD`）と読んだ時刻（UTC のミリ秒）。障害情報・依頼の期間・前回の撮り方はこの時刻で判断する |
| `store`・`target` | 撮像依頼の保存先の名前（`requestStores[].label`）、書き出すシステム（`requestExports[].system`、`null` はすべて） |
| `timeDisplay` | 時刻の表示（`jst`・`utc`）。文に出る時刻の書き方 |
| `settings` | 設定ファイルのうち計算が読むところだけ（JSON。コメントなし）: `requestStores`・`requestExports`・`imageCatalogs`・`cloudForecast`・`timeZones`・`satelliteKinds`（`day_material.SETTINGS_KEYS`）。サインインやほかのサービス、この PC のフォルダなどは送らない |
| `satellites` | 撮像計画の衛星（センサーのモードごと、別名つき）: `SatelliteSpec` の項目そのまま（`outages` は空でよい。ツールが付け直す） |
| `outages`・`outageProblem` | 衛星の障害情報（`Outage` の項目そのまま。`closed` は `[[昇交か, "right" \| "left"], …]`。`plan/outages.py` の `DIRECTIONS`）と、読めなかった理由 |
| `names` | 衛星の別名の組（名前の配列の配列）。`null` は別名の表なし |
| `nameKinds` | 別名の種別（`[別名, 種別]` の配列。衛星名の対応表に種別のある別名だけ。なければ項目なし） |
| `forecast` | 雲量予報: `asked`（予報を取りに行けるか。ページは取れるなら `true`）、`series`（格子のキー → `{"times": [ミリ秒], "cover": [% か null]}`）、`issued`、取れなかったら `error`（文） |
| `reads` | フィーチャーサービスから読んだもの（下） |
| `notes` | 読む前の「地域の形に合わせる」が言ったこと（MIKAGE だけ。ページは空） |
| `schemas` | システムのファイルの JSON Schema（`requestExports[].schema` がファイルのもの。`target` によらず全部のシステムの。計算のあとで書き出すシステムを変えられるため）: `{パス: {"schema"} \| {"error"}}`。ローカルのファイルなので MIKAGE だけが入れる。ページの材料にはないので、ページから呼ぶ計算ではそのシステムのファイルは作れない（表示は作れる）。書き出しは MIKAGE が自分の材料で行う |

### 読んだもの（`reads`）

```json
{"layers": [{"url": "https://…/Requests/FeatureServer/1", "info": {…レイヤーの情報…}}],
 "answers": [
   {"op": "query", "url": "https://…/Requests/FeatureServer/1", "where": "…", "outFields": "*", "geometry": true, "extra": {},
    "features": [...]},
   {"op": "ask", "url": "https://…/Catalog/FeatureServer/0/query", "params": {"where": "…", "geometry": "{…}", …}, "answer": {…}}
 ]}
```

- `query` は MIKAGE の `EsriClient.query_all` 1 回分（条件に合う全部。ページングはまとめる）。`geometry: true` は形も（`outSR=4326`）、`extra` はほかのパラメーター（`orderByFields` など）、`cut`・`limit` は先頭だけ取ったとき
- `ask` は `EsriClient.ask` 1 回分（`…/query` に `params`。画像カタログの範囲の問い合わせなど）。`answer` はサーバーの答えの JSON
- 読めなかったときは `features`・`answer` の代わりに `"error": {"kind": "EsriError" など, "message", "code", "detail"}`。計算は、サーバーを読めなかったときと同じに続く
- 日付は、設定ファイルの `timeZones` で直したあとの値（MIKAGE が受け取った値）。`where` の日時も直す前（MIKAGE の中の値）
- `layers` は計算がレイヤーの情報を見るもの（`client.layer`）。`features` の問い合わせだけのレイヤーには要らない
- 答えを探すときの照らし合わせ: URL は末尾の `/` なし、`where` は引用符の外の空白を 1 つに、`outFields` は名前の集まり（順と大小文字を問わない）、JSON の値（`geometry` など）はキーの順と空白を問わない。`f`・`token` は見ない

何を読むかは MIKAGE の「計算」（`day_files.gather_day`）が決める。依頼の台帳（全件）、依頼グループ、まだ追う出力履歴（`history_where(open_rows=True)`）、撮像済み・撮像待ちの範囲（その行の撮像の範囲を `SHOT_ID IN (…)` で、撮像済みの行を依頼ごとに、画像カタログを日と範囲で）、前回の撮り方（`LOOK_BACK_DAYS` 前からの撮像済みの行と撮像の範囲）、年間上限（上限・配分・期間の撮像の範囲・その出力履歴）、軌道の使用時間（前後の日の撮像の範囲）、書き出し済みの撮像の時刻（その日の採用・未判定の行があるときだけ。対象日の撮像の範囲を `shot_days_where(対象日, 対象日)` で、形なし）。`where` の組み立てと分け方（`IN` の件数: 撮像済み・撮像待ち 100、前回の撮り方 200、年間上限 500 ずつ）は MIKAGE の関数のとおりにする。ページの読み方が MIKAGE と同じかは、同じモックのデータで MIKAGE とページが作った材料を比べて確かめる（ツールに渡して `misses` が空、`view` が同じ）。

手元での確かめ方（MIKAGE のフォルダの親で）:

```
python3 -m mikage.core.request.day_tool sample sample_material.zip      # 練習モードのサンプルの材料
python3 -m mikage.core.request.day_tool compute sample_material.zip     # Web ツールと同じ計算。結果の JSON
python3 -m mikage.core.request.day_tool compute material.zip --changes '[{"op":"hold","keys":["…"]}]' --write '{"run": 1797728400000}'
```

## 版

- 材料・結果の `version` は形が変わったら上げる（ツールは知らない版の材料を断る）
- 計算の中身は MIKAGE の版（`mikage`）。MIKAGE を新しくしたら Web ツールを書き出し直して公開し直す。MIKAGE は自分と版が違うツールの答えを使わず、手元で計算する。版は `metadata.txt` の `version` なので、zip を `build_zip.py --version …` か `make_plugin_repo.py` で作って版を変える（いつも `0.4.0` のままだと、古いツールの答えに気づけない）

## MIKAGE から呼ぶ（段階 2）

設定ファイル `dailyService`（[設定ファイル](admin/config-file.md)）:

```jsonc
"dailyService": { "url": "https://gis.example/server/rest/services/MIKAGE/MikageDaily/GPServer", "use": "server", "timeoutSeconds": 180 }
```

- `url` は …/GPServer か …/GPServer/DailyPlan。文字列なら URL だけ（`use` は `server`）
- `use`: `server` は部品「撮像計画ファイル出力」が Web ツールで計算する（ページも直接呼べる）。`local` は書かないのと同じ（この PC で計算）
- `timeoutSeconds`: 1 回の計算を待つ秒数（10〜1800、既定 180）。過ぎたらジョブを取り消してこの PC で計算する

部品の動き（`use` が `server` のとき。ドックは今までどおりこの PC で計算する）:

1. 「計算」: MIKAGE が地域の形に合わせてから材料を読み（`read_material`）、.zip にしてアップロードし、手の変更なしで計算させる。答えの `view` をそのまま出す
2. 手の変更: それまでの手の変更を全部つけて計算し直させる（アップロードは使い回す）。ツールが断った変更（手元でも断られるもの）は足さない。最適化も手の変更の 1 つとして送る。途中で止めると（`/plan_files/stop`）、ジョブを取り消して前の案のまま。この PC で計算しているときは、その時点の案になる
3. 書き出しの確認: `write: {"run"}` で計算させ、ファイルと行を受け取る。ほかのシステムの出力履歴（`others`）と前回の出力履歴の数は MIKAGE が読んで確かめる
4. 書き出し: 受け取ったファイルを MIKAGE がシステムのフォルダに書く（監査ログの行に `computed`・`material`）。書けなかったファイルがあれば `failed` をつけて行を作り直させ、行を保存する
5. パネルを閉じたとき（計算し直し・6 時間・パネル 8 つを超えた分）はアップロードを消す

ツールが計算できないとき（届かない・失敗・時間切れ・版が違う・別の材料の答え）は、同じ材料をこの PC で計算する（`compute(use=False)`）。答えの `text` の後ろにわけが付き、そのパネルはそれからこの PC で計算する（次の「計算」でまたツールを試す）。材料に足りない読み込み（`misses`）があったときは、この PC で読みながら計算し直す。

部品の答えには `computed: {"on": "server" | "here", "why"}` が付く（どこで計算したか）。

## ページから呼ぶ（段階 3）

ページ（mikage-analysis）の作り: 材料は `src/daily/material.ts`（読み方は `reads.ts`、答えの記録は `recorder.ts`）、ツールを呼ぶのは `src/daily/service.ts`（読むだけの例外はこのファイルだけ）、部品の動きは `src/dash/plan-daily.ts` と `src/dash/inputs/PlanFiles.tsx`。ページの材料と MIKAGE の材料が同じ計算になるかは、ページの e2e `tests/e2e/daily-material.test.ts`（模擬サーバーで両方の材料を作り、`day_tool.compute` に通して `misses` が空・`view` が同じかを見る）が確かめる。

- 設定: 部品の state の `daily`（`{"service": "…/GPServer", "task": "…/GPServer/DailyPlan", "use", "timeoutSeconds", "mikage"}`、設定がなければ `null`）。`mikage` はこの MIKAGE の版で、ページは版の違うツールの答えを使わない（MIKAGE に計算を頼む）。ページは設定ファイルを自分で読まない。直接呼ぶのは `use` が `server` のときだけ
- トークン: `mikage/token {url}` は、`use` が `server` のとき、`dailyService` のサービスの URL の下（GPServer・`uploads/upload`・`uploads/{id}/delete`・`DailyPlan/submitJob`・`jobs/{id}`・`jobs/{id}/results/result`）にも答える（`core/analysis_server.daily_covers`）。`direct: false` のときは、ページはツールを呼ばずに MIKAGE の `run` に計算を頼む
- 読むだけの例外: このツールのアップロード・submitJob・ジョブ・結果・アップロードの削除だけ
- 書き出しの頼み: `POST mikage/input/plan_files/run {session, store?, day, system?, changes?, stamp?}`。`changes` は `/change` に送るのと同じ本体（`op`・`keys`・`before`・`last`・`on`・`system`・`plan`。`session` なし）を順に並べたもの（2000 件まで）。MIKAGE は自分で材料を読み、ツールかこの PC で計算して `changes` を順に当て、今の `run` と同じ答えを返し、`stamp` を送ったときは `same`（`view.stamp` が同じか）を足す。`same` なら同じ `session` で `prepare` → `write` を続ける。違えば MIKAGE の計画を見せて「データが変わったため計画が変わった」と出す
- `stamp` を送ったときは、計算のあとで台帳などが変わって当てられなくなった手の変更（その候補がもうない など）を飛ばして計算し、`same: false` と `skipped`（飛ばした変更のわけ: `["手の変更（2 番目）: 候補が見つからない…"]`）を返す。Web ツールは並び全体を断るので、断られた変更を 1 つずつ外して計算し直す。`stamp` なしの `run` は今までどおり断る（`手の変更（n 番目）: …`）

## 模擬の Web ツール（開発・テスト）

`scripts/mock_esri/mock_esri.py` は `{base}/arcgis/rest/services/MikageDaily/GPServer/DailyPlan` で MIKAGE の計算を動かし（ArcGIS Server が公開したツールを動かすのと同じ `day_tool.serve`）、`config.mock.jsonc` に `dailyService`（`use: server`）を書く（`--no-daily` で出さない）。練習モードのサーバー（`core/training/server.py`）の GP の置き場（`GpTool`）を使う: `uploads/upload`（multipart）・`uploads/{id}`・`uploads/{id}/delete`・`DailyPlan/submitJob`（その場で計算し、答えは `esriJobSucceeded` か `esriJobFailed`）・`jobs/{id}`・`jobs/{id}/results/result`・`jobs/{id}/cancel`。練習モードには出さない。
