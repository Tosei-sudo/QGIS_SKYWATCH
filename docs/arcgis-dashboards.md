# ArcGIS ダッシュボード（撮像計画・観測結果・地名）の構成とビュー

ArcGIS Enterprise の Dashboards で、MIKAGE が書く Esri のテーブルを見るためのお試しの構成案（撮像計画系 4 つ・観測結果系 4 つ・地名系 3 つ）と、そのためのビュー 16 本（`tools/arcgis/dashboard_views_oracle.sql`、Oracle・ST_Geometry）。ダッシュボードだけでは数えられないもの（依頼単位の件数・対象物ごとの最新・年間上限の残り・定点の未撮像日数・地名ごとの平常との差など）をビューで補う。2026-11-18 に tsudo の依頼（「何種類かお試しで ArcGIS ダッシュボードを作りたい。撮像計画系と観測結果系」）で作り、同じ日に観測記録の `NAMED_AREA_OBJECTID` を軸にした地名系を足した（「せっかく NAMED_AREA_OBJECTID があるので、これを活用したダッシュボードも欲しい」）。2026-12-01 に観測記録の可動部（クレーンのブームなど）の O4 と `VW_OBS_PART` を足した（tsudo「第二段階と最後まで進んで」）。2026-12-03 に、地図・リスト・表の色と古さの透明度をビューの列にした（tsudo「透明度とか色を属性から接続して公開すれば変えられるじゃん？そのための属性をビューに追加してもいいかな」。[色・透明度の列](#色透明度の列)）。2026-12-06 に、地名ごとに「この地名の中・ほかの地名の中・地名なし」の数を分類ごとに並べる `VW_NAMED_AREA_INOUT` と N2 の表を足した（利用者の「観測記録の関心地域の内外の数量を分類ごとに見たい」に、tsudo「NAMED_AREA_OBJECTID内の数、そのほかのNAMED_AREA_OBJECTID内の数、NAMED_AREA_OBJECTIDがNULLの数の３列」「1画像、1NAMED_AREA、1種別で1行」。[地名の中と外を分類ごとに数える](#地名の中と外を分類ごとに数える)）。2026-12-10 に、「A か B」と判読した記録の候補の種別を `VW_OBS_RECORD` の列と `VW_OBS_CANDIDATE` で見られるようにした（[候補の種別](#候補の種別)）。

| 系 | ダッシュボード | 主な読者 | 答える問い | 読むもの |
| --- | --- | --- | --- | --- |
| 撮像計画 | [P1 撮像予定（今日・明日）](#p1-撮像予定今日明日) | 依頼者 | 自分の依頼はその日の計画に入ったか | `VW_PLAN_REQUEST_DAY`・`VW_PLAN_HISTORY`・`VW_PLAN_SHOT` |
| 撮像計画 | [P2 採否の振り返り](#p2-採否の振り返り) | 計画担当・管理者 | どのシステム・グループで不採用や見送りが多いか、その理由は | `VW_PLAN_REQUEST_DAY`・`VW_PLAN_HISTORY` |
| 撮像計画 | [P3 年間撮像上限](#p3-年間撮像上限) | 計画担当・管理者 | センサー・モードごとに枚数はあと何枚か、このペースで年度末まで足りるか | `VW_PLAN_QUOTA_USAGE`・`VW_PLAN_QUOTA_MONTH`・`VW_PLAN_SHOT` |
| 撮像計画 | [P4 定点の撮れ具合](#p4-定点の撮れ具合) | 計画担当 | 何日も撮れていない定点はどこか、衛星の障害は | `VW_PLAN_FIXED_POINT`・`TBL_SATELLITE_OUTAGE` |
| 観測結果 | [O1 対象物の台帳](#o1-対象物の台帳) | 観測担当・判読者 | すべての対象物について、最後にいつどこで見たか | `VW_OBS_THING`・`VW_OBS_RECORD` |
| 観測結果 | [O2 場所ごとの動き](#o2-場所ごとの動き) | 観測担当・管理者 | どの地名で何が増えているか | `VW_OBS_RECORD` |
| 観測結果 | [O3 判読の進み具合](#o3-判読の進み具合) | 班長・管理者 | 画像の分担はどこまで終わったか、だれが何件記録したか | `TBL_ASSIGNMENT`・`VW_OBS_RECORD` |
| 観測結果 | [O4 可動部の状態](#o4-可動部の状態) | 観測担当・管理者 | ハッチ・ブームなどがいまどうなっているか、いつもより多いか、いつ変わったか | `VW_OBS_PART` |
| 地名 | [N1 いつもと違う地名](#n1-いつもと違う地名) | 観測担当・管理者 | どの地名で、いつもより多く（少なく）記録しているか | `VW_NAMED_AREA_STATUS`・`VW_NAMED_AREA_WEEK`・`VW_OBS_RECORD` |
| 地名 | [N2 地名カルテ](#n2-地名カルテ) | 観測担当・依頼者・ほかの部署 | この地名でいま何が起きているか、この地名の中と外で分類ごとにどれだけ見たか（管理番号のリンクで開く） | `VW_NAMED_AREA_STATUS`・`VW_NAMED_AREA_WEEK`・`VW_NAMED_AREA_THING`・`VW_NAMED_AREA_INOUT`・`VW_OBS_RECORD`・`VW_ALERT_LOG` |
| 地名 | [N3 地名の付け方の点検](#n3-地名の付け方の点検) | 管理者（属性ルールを入れた人） | 記録に地名が正しく付いているか、入れ直しや地名の追加が要るか | `VW_OBS_RECORD`・`VW_NAMED_AREA_STATUS` |

役割の分け方: プラグインは「いま手を動かす作業」（観測記録ドックの一覧は開いている画像の記録だけ、撮像予定ドックは 1 日ずつ）、ダッシュボードは「期間をまたぐ振り返り」と「QGIS を使わない人（依頼者・管理者）が見るもの」。

前提:

- 日時は UTC で保存されている。`TARGET_DATE` は対象日の日本時間 0 時。ビューが作る日付（`..._DATE`）も同じく「日本時間 0 時を UTC で」持つので、ダッシュボード（ブラウザーの日本時間）でそのまま日本の日になる
- 観測記録・不可範囲は論理削除（`DELETED_AT` が入った行は削除済み）なので、ビューで除く
- 雲などで見えなかった記録（「不可」、2026-11-19）は `UNSEEN_REASON` に理由が入り `PRESENT` は空。ビューでは `PRESENT_LABEL` が「不可」、`LOOKED` が 0。対象物の「最後に見た」・地名の件数には数えない。不可範囲（`TBL_OBSERVATION_AREA` の `UNSEEN_REASON` あり）は判読の進み具合で数える（確認範囲は 2026-12-05 に廃止。`UNSEEN_REASON` のない行は数えない）。ビューは両方のテーブルに `UNSEEN_REASON` を足してから作り直す（`create_tables.py` をもう一度実行すれば足りない属性だけ足される）
- 消失と不在（2026-12-18）: いない記録（`PRESENT` = 0）は `VW_OBS_RECORD` の `ABSENCE` で分かれる。その対象物の記録を見た日時の順に並べ、すぐ前の見た記録が在なら「消失」（いなくなった 1 回）、前がない・前もいないなら「不在」（まだ来ていない、または消失のあとも続けていない）。画像があとから間に登録されても、保存した値から毎回求めるので書き換えずに合う。いなくなった回数は `ABSENCE` = 消失 で数える。`PRESENT_LABEL` の「消失」は不在も含む「いない」記録すべて（前からの絞り込み「消失以外」をそのまま使うため変えない）
- 依頼者向けのものは出力履歴を読み、台帳（`TBL_IMAGING_REQUEST`）は読まない。台帳を読むのは計画担当向けの P4 だけで、属性は足さない
- ビューの名前は `VW_` で始め、ほかは `TBL_` の命名の決まり（大文字・`_` 区切り・30 文字以内）に合わせる。書き込めない表だと名前で分かるようにするため
- P1 は [arcgis-setup.md](arcgis-setup.md) の「3. 撮像予定（採否）のダッシュボード」の改良

## 撮像計画系

4 つとも、出力履歴・撮像の範囲・年間上限のテーブルから作ったビューを読む。状態の言葉（採用・不明・不採用・見送り・要求外）と色は、プラグインの「撮像予定」ドックと同じ（採用 = 緑、不明 = 青、不採用 = 赤、見送り = 灰、要求外 = 紫）。色は `PLAN_COLOR` の列に入っている（[色・透明度の列](#色透明度の列)）。

### P1 撮像予定（今日・明日）

依頼した人が、自分のチームの依頼がその日の計画に入ったかを 1 画面で見る。手順書の案との違いは、件数を「依頼の件数」で数えること（1 日に何回も撮る依頼や衛星で分担した依頼を 1 件に）と、撮像済みを採用に含めること。

| 要素 | データ | 設定 |
| --- | --- | --- |
| 日付セレクター「対象日」（ヘッダー） | — | 既定「今日」、「明日」も選べる。下の全要素を `TARGET_DATE` で絞る |
| カテゴリ セレクター「チーム」「依頼者」 | `VW_PLAN_REQUEST_DAY` の `GROUP_LABEL`・`REQUESTER` | 既定はすべて。URL パラメーターで既定のグループを渡せるようにし、グループごとのブックマークを配る。部ごとにまとめるなら `TOP_GROUP`（いちばん上の親チーム）のセレクターを足す |
| インジケーター「計画に入った」「不明」「不採用」「見送り」「要求外」 | `VW_PLAN_REQUEST_DAY` | `PLAN_STATE` ごとの件数。「計画に入った」は参照値を全件にして `{percentage}` も出す |
| マップ | Web マップ（`VW_PLAN_HISTORY` を `PLAN_COLOR` で塗り（[属性による色](#地図を色の列で塗る)。個別値で塗るなら `PLAN_STATE`）、`VW_PLAN_SHOT` を塗りなしの破線） | 依頼の範囲と、まとめて撮る範囲を重ねる |
| テーブル「その日の計画」 | `VW_PLAN_HISTORY` | 列 `PLAN_STATE`・`REQ_NAME`・`MANAGEMENT_NO`・`SYSTEM`・`SATELLITE`・`PASS_TIME`・`ADOPTION_REASON`。並べ替え `PASS_TIME`。`PLAN_STATE` のセルを `PLAN_COLOR` で塗る（[Arcade の書式設定](#リストテーブルインジケーターの色)）。行を選ぶと地図がその範囲へ |
| 系列グラフ「日ごとの採否」 | `VW_PLAN_REQUEST_DAY` | カテゴリ `TARGET_DATE`（日）、分割 `PLAN_STATE`、積み上げ。日付セレクターは効かせず、固定の絞り込み `DAY_OFFSET` が -30〜1 |

- 壁に映す用途なら日付セレクターをやめ、各要素の固定の絞り込みを `DAY_OFFSET` = 0（今日）・1（明日）にすると、日が変わってもそのまま使える

### P2 採否の振り返り

計画担当が月に 1 回、どのシステム・グループで不採用や見送りが多いかと、その理由を見る。

| 要素 | データ | 設定 |
| --- | --- | --- |
| 日付セレクター「期間」 | — | 範囲、既定は過去 30 日。`TARGET_DATE` で絞る |
| カテゴリ セレクター「システム」「チーム」 | `VW_PLAN_HISTORY` の `SYSTEM`・`GROUP_LABEL` | 複数選択 |
| インジケーター「計画に入った割合」「不採用」「見送り」「撮れた割合」 | `VW_PLAN_REQUEST_DAY`（要求外を除く） | 割合は値 = 該当の件数、参照値 = 全件で `{percentage}` |
| 系列グラフ「システム別の採否」 | `VW_PLAN_HISTORY` | カテゴリ `SYSTEM`、分割 `PLAN_STATE`、100% 積み上げ |
| 系列グラフ「週ごとの推移」 | `VW_PLAN_REQUEST_DAY` | カテゴリ `TARGET_DATE`（週）、分割 `PLAN_STATE` |
| 棒グラフ「不採用の理由」「見送りの理由」 | `VW_PLAN_HISTORY` | カテゴリ `ADOPTION_REASON`（`PLAN_STATE` = 不採用）・`REASON`（見送り）、多い順に 10 件 |
| 棒グラフ「不採用が続く依頼」 | `VW_PLAN_REQUEST_DAY` | カテゴリ `REQ_NAME`、`PLAN_STATE` = 不採用の件数、多い順に 10 件 |

- 理由は文字のまま数えるので、結果ファイルが理由を決まった言葉で返すシステムほど役に立つ。自由文が多いときは、この 2 つをテーブルに変える

### P3 年間撮像上限

センサー・モードごとに今年度の残り枚数と、このペースで年度末まで足りるかを見る。数え方はプラグインの「年間撮像上限」の画面と同じ（消費 = 当初の消費 + 撮像済み − 数えない枚数、残り = 上限 − 消費 − 見込み）。

| 要素 | データ | 設定 |
| --- | --- | --- |
| カテゴリ セレクター「センサー・モード」 | `VW_PLAN_QUOTA_USAGE` の `QUOTA_LABEL` | 1 つ選ぶ。右のゲージ・累計グラフ・撮像の一覧を絞る（撮像は `SENSOR`・`SENSOR_MODE` で） |
| 系列グラフ「上限ごとの消化」 | `VW_PLAN_QUOTA_USAGE` | フィーチャごと、横棒で `CONSUMED`・`PENDING_SCENES`・`REMAINING` を積み上げ。`QUOTA_STATE`（上限超過・残りわずか・ペース超過・順調）のラベルを横に。リストで並べるなら行の印を `QUOTA_COLOR` で |
| ゲージ「使った割合」 | `VW_PLAN_QUOTA_USAGE` | 値 `USED_PCT`、目安の線を `YEAR_PCT`（年の過ぎた割合） |
| 詳細「このままだと」 | `VW_PLAN_QUOTA_USAGE` | `YEAR_TEXT`・`REMAINING`・`PACE`・`RUNS_OUT_DATE`（上限に届く日の見込み） |
| 系列グラフ「月ごとの消費と累計」 | `VW_PLAN_QUOTA_MONTH` | フィーチャごと、カテゴリ `MONTH_TEXT`。棒 `USED_SCENES`、線 `CUM_CONSUMED`、破線 `PACE_LINE`（均等に使ったとき） |
| テーブル「数えた撮像」 | `VW_PLAN_SHOT` | `QUOTA_STATE` が撮像済み・見込み。列 `TARGET_DAY`・`SATELLITE`・`SENSOR_LABEL`・`SCENES`・`UNCOUNTED_SCENES`・`UNCOUNTED_REASON`・`REQ_NAMES` |

- 上限の行がないセンサーは出ない（プラグインと同じ「行がなければ上限なし」）。上限を空にした行は `QUOTA_STATE` が「上限なし」で、消費だけ数える

### P4 定点の撮れ具合

計画担当が、何日も撮れていない定点と、その原因になりそうな衛星の障害を並べて見る。「遅れ」は繰り返しの間隔（毎日・間隔:3・曜日:月水金）で割った回数なので、毎日の依頼と週 1 回の依頼を同じ物差しで比べられる。

| 要素 | データ | 設定 |
| --- | --- | --- |
| カテゴリ セレクター「チーム」 | `VW_PLAN_FIXED_POINT` の `GROUP_LABEL` | 複数選択 |
| インジケーター「3 回分以上あき」「まだ撮れていない」「有効な定点」 | `VW_PLAN_FIXED_POINT` | `GAP_CLASS` ごとの件数 |
| マップ | Web マップ（`VW_PLAN_FIXED_POINT` を `GAP_COLOR` で塗る。個別値なら `GAP_CLASS`） | ポップアップに最後に撮れた日・直近 30 日の内訳 |
| リスト「あいている順」 | `VW_PLAN_FIXED_POINT` | 並べ替え `LATE_TURNS` の多い順。行に `GAP_COLOR` の印、`REQ_NAME`、最後に撮れた日、「30 日で 出した n 日・計画に入った n 日・撮れた n 日」。選ぶと地図がその範囲へ |
| 棒グラフ「30 日の内訳」 | `VW_PLAN_FIXED_POINT` | フィーチャごと、カテゴリ `REQ_NAME`、系列 `IN_PLAN_30`・`DECLINED_30`・`HELD_30`（どこで止まっているか） |
| リスト「衛星の障害（復旧前）」 | `TBL_SATELLITE_OUTAGE` | 絞り込み `RECOVERED_AT` が空。`SAT_NAME`・`OUTAGE_REASON`・`EXPECTED_END` |

- 台帳を読むのはこのダッシュボードだけ（有効な定点の一覧と範囲のため）。依頼者には公開しない想定

## 観測結果系

4 つとも、削除していない観測記録だけを読む。分類のパス（`船舶 > 貨物船 > コンテナ船`）はビューで大分類・2 段目・いちばん下に分けてあるので、ダッシュボードのカテゴリとしてそのまま使える。「見た日」は画像の撮像日時（なければ記録した日時）で、プラグインの「流れ」と同じ（`core/obs/flows.py` の `time_key`）。

### O1 対象物の台帳

観測記録ドックに対象物の一覧はない（2026-11-18 から一覧は「この画像」だけで、対象物の流れは行の「流れ」から 1 つずつ見る）ので、対象物全体を見渡すのはこのダッシュボード。対象物 1 つを 1 行にして、最後にいつ・どこで見たか、何枚の画像で見たかを並べ、選んだ対象物の記録を地図と時系列でたどる。

| 要素 | データ | 設定 |
| --- | --- | --- |
| カテゴリ セレクター「大分類」「最後に見た時期」 | `VW_OBS_THING` の `ROOT_KIND`・`AGE_CLASS` | 時期は 1 か月以内・1〜3 か月前・3〜12 か月前・1 年以上前 |
| カテゴリ セレクター「組織」（組織台帳を使うとき） | `VW_OBS_THING` の `LAST_ROOT_ORG_LABEL`・`LAST_ORG_LABEL` | 上の組織（海軍など）で選んでから下の組織で絞る。最後に見たときの組織（[組織の列](#組織の列を足す)） |
| カテゴリ セレクター「対象物の名前」 | `VW_OBS_THING` の `THING_NAME` | ドロップダウンにして検索を有効に（船名・機番を打って探す） |
| インジケーター「対象物の数」「うち 1 か月より前」 | `VW_OBS_THING` | 2 つ目は `IN_LAST_MONTH` = 0（1 か月以上見ていないもの） |
| リスト「対象物」 | `VW_OBS_THING` | 並べ替え `LAST_SEEN_AT` の新しい順。行に `AGE_COLOR` の印、`THING_NAME`・`LEAF_KIND`・最後に見た日と場所・`SEEN_COUNT` 回、`LAST_QUANTITY` が 2 以上なら「×n」（まとめて記録した対象物の最後の数量）。選ぶと下の記録を `OBJECT_ID` で絞り、地図をその位置へ |
| マップ | Web マップ（`VW_OBS_THING` を `AGE_COLOR` で塗り（個別値なら `AGE_CLASS`）、`VW_OBS_RECORD` を小さな点で。点は `FADE_PCT` で古いほど薄く） | 対象物を選ぶと、その記録の点だけが残り、動いた跡が見える |
| 系列グラフ「見た日」 | `VW_OBS_RECORD` | カテゴリ `SEEN_DATE`（週）、分割 `ACTIVITY`。対象物の選択で絞られる |
| テーブル「記録」 | `VW_OBS_RECORD` | 列 `SEEN_AT`・`IMAGE_NAME`・`ACTIVITY`・`PRESENT_LABEL`・`QUANTITY`・`PLACE_LABEL`・`NOTE`・`SOURCE_LABEL`・`OBSERVER` |

- 数量（2026-11-24）: 1 件で「車両 ×30」のようにまとめて記録した対象物は、1 行のまま `LAST_QUANTITY`（最後の数量）・`MAX_QUANTITY`（いちばん多かった数量）を持つ。インジケーター「対象物の数」は行の数（まとめたものも 1）なので、台数を出したいときは `LAST_QUANTITY` の合計のインジケーターを並べる
- 対象物の名前・分類は最後に書かれたもの。プラグインは「同じ系統でより細かい分類」があればそちらを使うので、分類が「船舶」だけの画像が最後だと、ここでは粗い分類になる

### O2 場所ごとの動き

どの地名で何が増えているかを、月ごとの推移と地図で見る。地名は観測記録の `NAMED_AREA_OBJECTID`（[属性ルール](arcgis-setup.md#属性ルール記録の地名の-objectid)で入れる）で引く。

| 要素 | データ | 設定 |
| --- | --- | --- |
| 日付セレクター「期間」 | — | 範囲、既定は過去 6 か月。`SEEN_DATE` で絞る |
| カテゴリ セレクター「大分類」「活動」「地名の種類」 | `VW_OBS_RECORD` の `ROOT_KIND`・`ACTIVITY`・`PLACE_KIND` | 複数選択 |
| カテゴリ セレクター「組織」（組織台帳を使うとき） | `VW_OBS_RECORD` の `ROOT_ORG_LABEL`・`ORG_LABEL` | 複数選択。棒グラフの分割を `ROOT_ORG_LABEL` にすると、地名ごとにどこの組織の対象物が多いかが見える |
| 系列グラフ「月ごとの件数」 | `VW_OBS_RECORD` | カテゴリ `SEEN_MONTH`、分割 `ROOT_KIND`、積み上げ。台数で見るときは統計を「合計」・フィールド `QUANTITY` に（まとめて記録した 30 台は 30、消失・不可は 0） |
| 棒グラフ「地名ごと」 | `VW_OBS_RECORD` | カテゴリ `PLACE_LABEL`、件数の多い順に 15 件。棒を選ぶと地図とグラフをその地名で絞る |
| マップ | Web マップ（`VW_OBS_RECORD` をヒートマップ、拡大すると `ROOT_KIND` で色分けした点（`FADE_PCT` で古いほど薄く）。`TBL_NAMED_AREA` を塗りなしで） | 表示範囲でほかの要素を絞る |
| テーブル「最新の記録」 | `VW_OBS_RECORD` | 並べ替え `SEEN_AT` の新しい順。列 `SEEN_AT`・`PLACE_LABEL`・`LEAF_KIND`・`OBJECT_NAME`・`ACTIVITY`・`NOTE` |

- 地名ごとの「平常との差」（前の 8 区間と比べて急に増えたもの）は [N1](#n1-いつもと違う地名) で見る。地名で絞らない全体の推移は、プラグインの「活動の推移」に任せる

### O3 判読の進み具合

班長が、画像の分担がどこまで終わったか、だれが何件記録したかを見る。分担（`TBL_ASSIGNMENT`）を使っているときだけ意味がある。

| 要素 | データ | 設定 |
| --- | --- | --- |
| 日付セレクター「担当にした日」 | — | 既定は過去 7 日。`TAKEN_DATE` で絞る |
| インジケーター「作業中」「保留」「今日完了」 | `VW_OBS_IMAGE_WORK` | `STATUS` ごとの件数。今日完了は `DONE_DATE` が今日 |
| 棒グラフ「担当者ごと」 | `VW_OBS_IMAGE_WORK` | カテゴリ `ASSIGNEE`、分割 `STATUS`、積み上げ |
| 系列グラフ「日ごとの記録」 | `VW_OBS_RECORD` | カテゴリ `SEEN_DATE` ではなく記録した日 `CREATED_AT`（日）、分割 `OBSERVER` |
| リスト「保留の画像」 | `VW_OBS_IMAGE_WORK` | `STATUS` = 保留。`IMAGE_NAME`・`ASSIGNEE`・`NOTE`・`DAYS_SINCE_TAKEN` 日 |
| リスト「完了だが記録 0 件」 | `VW_OBS_IMAGE_WORK` | `DONE_EMPTY` = 1（何もなかったのか、付け忘れかを確かめる） |
| 棒グラフ「確認の状態」（確認の流れを使うとき） | `VW_OBS_RECORD` | カテゴリ `REVIEW_LABEL`。この要素だけ `SUBMITTED` で絞らない（作業中の件数も見る）。確認待ちが積もっていれば確認者が足りない |
| 棒グラフ「衛星ごと」（任意） | `VW_OBS_IMAGE_WORK` | カテゴリ `SATELLITE`、値 `IMAGE_RECORDS`・`UNSEEN_AREAS` の合計（雲などで見えなかった範囲がどの衛星に多いか）。記録の件数だけなら `VW_OBS_RECORD` の `SATELLITE_LABEL` で数える |

- 担当者の記録の件数（`MY_RECORDS`）は、記録の作成者 `CREATED_USER` か記録者 `OBSERVER` が担当者と同じ名前のもの（大文字・小文字は区別しない）。記録者に表示名を入れている人は、作成者のほうで合う

### O4 可動部の状態

分類に[可動部](features/observations.md#可動部ハッチブームなど)の平面図（船のハッチ・ランプ、クレーンのブームなど）を作って記録しているときに、その状態を期間で見る。プラグインの「解析・処理 ▸ 可動部の状態…」と同じ問い（いまの一覧・状態ごとの対象物の数・変わった対象物）を、QGIS を使わない人にも見せる。`VW_OBS_PART` は記録の可動部 1 つが 1 行で、形状は持たない（テーブル）。

| 要素 | データ | 設定 |
| --- | --- | --- |
| カテゴリ セレクター「分類」「可動部」 | `VW_OBS_PART` の `LEAF_KIND`・`PART_NAME` | 「可動部」は 1 つ選ぶ（状態の選択肢は可動部ごとに違うため） |
| 日付セレクター「期間」 | — | 既定は過去 30 日。`SEEN_DATE` で絞る |
| インジケーター「いま開」 | `VW_OBS_PART` | `IS_LATEST` = 1 かつ `PART_STATE` = 開 の件数（対象物ごとの最新の状態） |
| 表「いまの一覧」 | `VW_OBS_PART` の `IS_LATEST` = 1 | 行 `OBJECT_NAME`、列 `PART_NAME`、値 `STATE_LABEL`（と `ANGLE_LABEL`・`POS_LABEL`）。セルを `STATE_COLOR` で塗る（[Arcade の書式設定](#リストテーブルインジケーターの色)。プラグインと同じ状態の色: 平面図で付けた色、開 `#2f9e44`・閉 `#868e96` などの決まった色、並び順の既定の色）。`STATE_CHANGED` = 1 の行を太字 |
| 系列グラフ「状態ごとの数」 | `VW_OBS_PART` | カテゴリ `SEEN_DATE`（日）、分割 `STATE_LABEL`、積み上げ。系列の色は列から取れないので、上の表と同じ色（`STATE_COLOR` の値）を系列ごとに手で付ける |
| リスト「変わった対象物」 | `VW_OBS_PART` | `STATE_CHANGED` = 1 か `TURN_DEG` >= 30 か `MOVE_PCT` >= 10。並べ替え `SEEN_AT` の新しい順。行に `OBJECT_NAME`・`PART_NAME`・`CHANGE_LABEL`・`SEEN_AT`・`PLACE_LABEL` |
| マップ | Web マップ（`VW_OBS_RECORD` の点） | 可動部は地図に描かない。表やリストの選択で記録の点を絞る |

- 1 対象物 1 日 1 件で数えるプラグインと違い、ダッシュボードは行（記録）の数。同じ対象物を同じ日に何枚もの画像で記録すると多く出る。ほぼ同じにしたいときは、統計を `OBJECT_ID` の個別の数にする
- 「平常との差」（直近の日と、その前の 8 日の平均）はプラグインの「可動部の状態」で見る。ダッシュボードで見るときは系列グラフに過去 8 日の平均の参照線を手で引く
- 通報（「開になった」「角度が変わった」）の条件は通報の条件テーブルの `PART_NAME`・`PART_STATES`・`PART_CHANGE`・`PART_TURN_DEG`（[通報](features/observations.md#通報注目の記録alertreports)）。ダッシュボードの `STATE_CHANGED`・`TURN_DEG` と同じ考え方（前の記録は、同じ対象物の同じ可動部の状態・角度を記録した最新のもの）

## 地名系

3 つとも、観測記録の `NAMED_AREA_OBJECTID`（[属性ルール](arcgis-setup.md#属性ルール記録の地名の-objectid)が入れる、記録の点を含むいちばん小さい有効な地名の `OBJECTID`）で地名（`TBL_NAMED_AREA`）を引く。空間の結合をしないので、ビューは軽く、地名の数が多くても速い。地名側の組織内の管理番号 `NAMED_AREA_ID` は、ダッシュボードのリンクと表示に使う。

- 1 件の記録は 1 つの地名（含むうちいちばん小さいもの）にだけ数える。湾の中の港の記録は港に数え、湾には足さない。大きさの違う地名を比べないよう、「地名の種類」で同じ種類どうしを並べる
- 件数は「消失」以外の記録。判読した画像の量にも左右される（画像の多い週は増える）ので、急に増えた地名は、対象物の数（`THINGS`）や記録の中身と合わせて見る
- 属性ルールを入れる前の記録で `NAMED_AREA_OBJECTID` が空のものは、どの地名にも数えない。前からある記録には、ArcGIS Pro のフィールド演算で同じ式を一度かけておく（[N3](#n3-地名の付け方の点検) で残りを確かめられる）

### N1 いつもと違う地名

どの地名で、いつもより多く（少なく）記録しているかを地図と一覧で見る。区間は今日で終わる 7 日ずつ（暦の週にしないのは、月曜の朝に「今週」が少なく見えないようにするため）。平常との差の決め方はプラグインの「活動の推移」（`core/dashboard.py` の `trends`）と同じで、直近 7 日を前の 8 区間の平均・ばらつきと比べ、2 ばらつき以上かつ 3 件以上多ければ「急に増えた」。「急に減った」（2 ばらつき以上少なく、平常が 3 件以上）はダッシュボード用に足した（プラグインにはない）。

| 要素 | データ | 設定 |
| --- | --- | --- |
| カテゴリ セレクター「地名の種類」「動き」 | `VW_NAMED_AREA_STATUS` の `PLACE_KIND`・`TREND_CLASS` | 複数選択。固定の絞り込み `ACTIVE_LABEL` = 有効 |
| インジケーター「急に増えた」「急に減った」「7 日に記録あり」「30 日に通報あり」 | `VW_NAMED_AREA_STATUS` | 地名の数。`TREND_CLASS` = 急に増えた・急に減った、`LAST_7D` > 0、`ALERTS_30D` > 0 |
| マップ | Web マップ（`VW_NAMED_AREA_STATUS` を `TREND_COLOR` で塗る: 急に増えた = 赤、急に減った = 青、平常 = 灰、記録なしは空なので枠だけ。個別値なら `TREND_CLASS`） | ラベル `PLACE_NAME`。表示範囲で一覧を絞る |
| テーブル「地名」 | `VW_NAMED_AREA_STATUS` | 並べ替え `TREND_SCORE` の高い順。列 `PLACE_LABEL`（地名（管理番号））・`PLACE_KIND`・`LAST_7D`・`NORMAL_7D`・`CHANGE_7D`・`THINGS_7D`・`ALERTS_30D`。行を選ぶと下の 2 つを `NAMED_AREA_OBJECTID`（地名側は `OBJECTID`）で絞り、地図をその地名へ |
| 系列グラフ「7 日ごとの件数と平常」 | `VW_NAMED_AREA_WEEK` | 統計（地名を選ぶまでは全地名の合計）、カテゴリ `WEEK_START_DATE`、棒 `USUAL_RECORDS` と `SURGE_RECORDS`（赤。急に増えた地名・区間の分）の合計を積み上げ、線 `NORMAL` の合計。地名を 1 つ選ぶと、その地名の件数と平常になる |
| テーブル「直近 7 日の記録」 | `VW_OBS_RECORD` | 固定の絞り込み `DAYS_AGO` が 0〜6・`PRESENT_LABEL` が消失以外。列 `SEEN_AT`・`LEAF_KIND`・`OBJECT_NAME`・`ACTIVITY`・`NOTE` |

- 「急に増えた」の目安（`UPPER_LINE` = 平常 + 2 ばらつき）は地名ごとの値なので、合計のグラフには出さず、N2 で出す

### N2 地名カルテ

地名 1 つの様子を 1 画面にまとめる。組織内の管理番号 `NAMED_AREA_ID` を URL パラメーターにして、ほかの台帳・メール・通報文から `…/dashboards/<id>#area=NA-0101` で開けるようにする。`OBJECTID` は地名のデータを入れ直すと変わるが、管理番号は変わらないのでリンクが切れない。

| 要素 | データ | 設定 |
| --- | --- | --- |
| URL パラメーター `area`（カテゴリ） | 6 つのデータの `NAMED_AREA_ID` | ダッシュボードの設定で、`VW_NAMED_AREA_STATUS`・`VW_NAMED_AREA_WEEK`・`VW_NAMED_AREA_THING`・`VW_NAMED_AREA_INOUT`・`VW_OBS_RECORD`・`VW_ALERT_LOG` の `NAMED_AREA_ID` を絞る |
| カテゴリ セレクター「地名」（ヘッダー） | `VW_NAMED_AREA_STATUS` の `PLACE_LABEL` | ドロップダウン・検索あり・1 つだけ選ぶ（URL なしで開いたとき用）。ほかの要素を `NAMED_AREA_ID` で絞る |
| 詳細「地名」 | `VW_NAMED_AREA_STATUS` | `PLACE_NAME`・`NAME_EN`・`PLACE_KIND`・`ACTIVE_LABEL`・`NAMED_AREA_ID`・`FIRST_SEEN_AT`〜`LAST_SEEN_AT`・`RECORDS_TOTAL` 件 |
| インジケーター「直近 7 日の記録」 | `VW_NAMED_AREA_STATUS` | 値 `LAST_7D`、参照値 `NORMAL_7D`（「平常 n より +n」）。数字の色を `TREND_COLOR` に（Arcade の書式設定。急に増えた = 赤） |
| インジケーター「いまいそうな対象物」「30 日の通報」 | `VW_NAMED_AREA_STATUS` | `THINGS_LAST_HERE`（最後に見たのがここで 1 か月以内の対象物。下に `QUANTITY_LAST_HERE`「数量 計 n」: まとめて記録した対象物の数量を足した数）・`ALERTS_30D`（下に `LAST_ALERT_AT`） |
| マップ | Web マップ（`VW_NAMED_AREA_STATUS` を `PLACE_COLOR` の枠だけ、`VW_OBS_RECORD` を `ROOT_KIND` で色分けした小さな点、`VW_NAMED_AREA_THING` を `WHERE_NOW` で色分けした大きな点。点は `FADE_PCT` で古いほど薄く） | 地名を選ぶとその範囲へ |
| 系列グラフ「7 日ごとの件数と平常」 | `VW_NAMED_AREA_WEEK` | フィーチャごと、カテゴリ `WEEK_START_DATE`、棒 `USUAL_RECORDS` と `SURGE_RECORDS`（赤）を積み上げ（急に増えた区間だけ赤くなる）、線 `NORMAL`、破線 `UPPER_LINE`（超えると急に増えた） |
| 系列グラフ「何を見たか」 | `VW_OBS_RECORD` | 固定の絞り込み `DAYS_AGO` が 0〜90、カテゴリ `SEEN_DATE`（週）、分割 `ROOT_KIND`、積み上げ |
| リスト「この地名の対象物」 | `VW_NAMED_AREA_THING` | 並べ替え `LAST_SEEN_AT` の新しい順。行に `THING_NAME`・`LEAF_KIND`・ここで最後に見た日・`SEEN_DAYS` 日・`WHERE_NOW`（その後ほかで見たなら `THING_LAST_PLACE`）、`LAST_QUANTITY` が 2 以上なら「×n」。選ぶと地図をその対象物へ |
| テーブル「最近の記録」 | `VW_OBS_RECORD` | 並べ替え `SEEN_AT` の新しい順。列 `SEEN_AT`・`LEAF_KIND`・`OBJECT_NAME`・`ACTIVITY`・`PRESENT_LABEL`・`NOTE`・`OBSERVER` |
| リスト「通報」 | `VW_ALERT_LOG` | 並べ替え `REPORTED_AT` の新しい順。行に `REPORT_NAME`・`OBJECT_NAME`・`LEAF_KIND`・`ACTIVITY`・`MANUAL_LABEL`（条件・手動）・`REPORTED_BY` |
| 日付セレクター「期間」 | — | 範囲、既定は過去 90 日。下の表の `SEEN_DATE` だけを絞る |
| テーブル「中と外（分類ごと）」 | `VW_NAMED_AREA_INOUT` | グループ化した値、カテゴリ `ROOT_KIND`（細かく見るなら `LEAF_KIND`）、値フィールド `THIS_AREA_QUANTITY`・`OTHER_AREA_QUANTITY`・`NO_AREA_QUANTITY`・`ALL_QUANTITY` の合計（列の名前は「この地名の中」「ほかの地名の中」「地名なし」「全体」）。件数で見るなら `..._RECORDS`。並べ替え「全体」の多い順 |

- 通報のフォーマットに管理番号（`place.id`）を入れておけば、受け取った人がその番号でカルテを開ける
- `WHERE_NOW` は「ここ（1 か月以内）」「ここ（1 か月より前）」「消失を確認」「その後ほかで見た」。いまいそうな対象物は「最後に見たのがここ」なので、見ていない間に出て行ったかは分からない
- 依頼者・ほかの部署に配るなら、管理番号ごとのリンクを地名の一覧（Excel など）に入れておく
- 「中と外（分類ごと）」の 3 列は、この地名に記録のある画像について、足すとその分類の記録の全体になる。ほかの地名・地名なしの列は、同じ画像のどの地名の行にも同じ記録が入るので、地名が 1 つに決まっているこのダッシュボードで使う（[地名の中と外を分類ごとに数える](#地名の中と外を分類ごとに数える)）

### N3 地名の付け方の点検

属性ルールを入れた人が、記録に地名が正しく付いているか、入れ直しや地名の追加が要るかを見る。`VW_OBS_RECORD` の `PLACE_STATE` で分ける。

| 要素 | データ | 設定 |
| --- | --- | --- |
| インジケーター「地名あり」「地名なし」「地名が見つからない」「無効な地名」 | `VW_OBS_RECORD` | `PLACE_STATE` ごとの件数。「地名が見つからない」が 1 件でもあれば赤 |
| 系列グラフ「月ごとの地名の付き方」 | `VW_OBS_RECORD` | カテゴリ `CREATED_AT`（月）、分割 `PLACE_STATE`、100% 積み上げ |
| マップ | Web マップ（`VW_OBS_RECORD` の `PLACE_STATE` が地名あり以外を点で、`VW_NAMED_AREA_STATUS` を枠だけ） | 地名の枠の中に「地名なし」「地名が見つからない」の点があれば、フィールド演算で入れ直す。枠の外に点が固まっていれば、地名を足す候補 |
| テーブル「点検の対象の記録」 | `VW_OBS_RECORD` | `PLACE_STATE` が地名あり以外。列 `PLACE_STATE`・`NAMED_AREA_OBJECTID`・`SEEN_AT`・`OBJECT_NAME`・`CREATED_USER` |
| テーブル「記録のない有効な地名」 | `VW_NAMED_AREA_STATUS` | `RECORDS_TOTAL` = 0・`ACTIVE_LABEL` = 有効。列 `PLACE_LABEL`・`PLACE_KIND`・`NAME_EN`（範囲がずれていないか、小さすぎないかの確認） |

- `PLACE_STATE`: 地名あり・地名なし（値が空: どの地名にも入らないか、ルールを入れる前の記録）・地名が見つからない（値の `OBJECTID` の地名がない: 地名のデータを入れ直した）・無効な地名（記録の後で地名の `ACTIVE` を 0 にした）
- 地名のポリゴンを直した後、前の記録の値が今の形と合っているか（別の地名に入るべきか）は、空間の結合をしないと分からないので、ここでは見ない。ポリゴンを直したら、プラグインの設定 `rerunRulesOnAreaChange` で記録のルールを動かすか（[地域を直したときに記録のルールを動かす](arcgis-setup.md#地域を直したときに記録のルールを動かす)）、フィールド演算をかけ直す（[arcgis-setup.md](arcgis-setup.md#属性ルール記録の地名の-objectid)）

### 地名の中と外を分類ごとに数える

利用者の「観測記録を、関心地域の中と外でそれぞれ分類ごとに何台（何隻）見たか」に答える（2026-12-06）。地名系のほかのビューと同じく、記録の `NAMED_AREA_OBJECTID`（記録を含むいちばん小さい地名）で数え、空間の結合はしない。

- **地名 1 つについて見る**（N2 の表「中と外（分類ごと）」）: `VW_NAMED_AREA_INOUT` は 1 行が 1 画像 × 1 地名 × 1 種別で、その画像の在の記録を「この地名の中」（`THIS_AREA_…`）・「ほかの地名の中」（`OTHER_AREA_…`）・「地名なし」（`NO_AREA_…`。どの地名にも入らない）に分けた件数（`…_RECORDS`）と数量の合計（`…_QUANTITY`）を持つ。3 つを足すと、その画像のその種別の全体（`ALL_…`）。行になるのは、その画像に記録のある地名 × その画像に記録のある種別なので、地名にその種別の記録がなくても行があり（この地名の中 0）、同じ画像のほかの場所の数は抜けない。地名で絞って足すと、その地名に記録のある画像についての中と外になる（記録の 1 件もない画像は入らない）
- **地名をまたいだ全体の中と外を見る**: 今の `VW_OBS_RECORD` で足りる。系列グラフ（グループ化した値）でカテゴリ `ROOT_KIND`、分割 `PLACE_STATE`（地名あり = どれかの地名の中、地名なし = 外）、統計は `QUANTITY` の合計（件数で見るなら「件数」）。固定の絞り込み `SUBMITTED` = 1・`PRESENT_LABEL` = 在
- `VW_NAMED_AREA_INOUT` のほかの地名・地名なしの列は、同じ画像のどの地名の行にも同じ記録が入る。地名を 1 つに絞らずに足すと二重に数えるので、地名で絞る要素（N2 のように URL パラメーターか 1 つだけ選ぶセレクター）で使う。画像ごとに見るなら、表のカテゴリを `IMAGE_NAME`（画像名）にする
- この地名の中は、記録の地名がその地名のものだけ。湾の中の港の記録は、湾の行では「ほかの地名」に入る（tsudo 2026-12-06「その地名だけ数える」。上位の地名には足さない、地名系のほかのビューと同じ決まり）
- 行になる地名は、記録に入っている `NAMED_AREA_OBJECTID` すべて。用途（`AREA_USE`）・有効（`ACTIVE`）にかかわらず数える（tsudo 2026-12-06「用途にかかわらず、NAMED_AREA_OBJECTIDが入っていたら集計してほしい」）。`AREA_USE`・`ACTIVE` は列にあるので、ダッシュボードで絞りたいときは固定の絞り込みにする。地名の台帳にない値（地名のデータを入れ直した）も行になり、`PLACE_LABEL` が「（台帳にない地名 OBJECTID）」になる（[N3](#n3-地名の付け方の点検) で入れ直す）
- [属性ルール](arcgis-setup.md#属性ルール記録の地名の-objectid)の式の例は、用途が関心地域だけの地名（共有の関心地域）を記録に付けない。その中の記録は「地名なし」か、その中の別の地名に数えられる。関心地域の中として数えたい地域は、プラグインの「地名・共有の関心地域」で用途を **両方** にしてから、`NAMED_AREA_OBJECTID` を入れ直す（設定 `rerunRulesOnAreaChange` があれば用途を変えた保存のときにプラグインが入れ直す。なければフィールド演算）
- 数えるのは在（見えたもの）で作業中でない記録（`SUBMITTED` = 1）。消失・不可は数えない
- 画像 ID のない記録は 1 件ずつ別の画像として数える

## 確認の状態

2026-12-05（観測記録の品質保証、[確認の流れ](features/observations.md#確認の流れ)）: `VW_OBS_RECORD` に記録の確認の状態の列を足した。`REVIEW_STATE`（作業中・確認待ち・差し戻し・確認済み。空は確認の流れを入れる前の記録）、`REVIEW_LABEL`（空なら「確認済み」）、`SUBMITTED`（作業中なら 0、ほかは 1）。

- 観測結果系・地名系の要素は、既定で **`SUBMITTED` = 1** に絞る（担当が完了していない作業中の記録を除く。プラグインの書き出しの既定「確認待ち以降」と同じ。tsudo「書き出し・ダッシュボードは確認待ち以降、作業中も選べる」）。データのフィルターに足す
- 作業中も見たいときは、カテゴリ セレクター「確認の状態」（`REVIEW_LABEL`、複数選択）を置いて、要素のフィルターの代わりにする。確認済みだけにするときは `REVIEW_LABEL` = 確認済み
- `VW_OBS_THING`・`VW_NAMED_AREA_*` は状態で絞らない（対象物の最後の記録・地名の件数は作業中の記録も数える）
- 作り直し: `TBL_OBSERVATION` に `REVIEW_STATE` を足してから（`create_tables.py` をもう一度実行）。列が増えるのは `VW_OBS_RECORD` だけなので、[組織の列の手順](#本番での適用手順ビューの作り直し)と同じく、このビューを消して作り直し、ジオデータベースに登録し直す（ほかのビューは流し直すだけ）

## 候補の種別

2026-12-10（[候補の種別](features/observations.md#候補の種別a-か-b-か分からないとき)）: 判読で種別を 1 つに決めきれず「A か B」と記録したときの候補（`TBL_OBSERVATION.KIND_CANDIDATES`、2〜5 個の分類か個体の JSON）。記録の種別（`KIND`）は候補の共通の上位なので、分類ごとの数・地名系のビューはその上位で 1 件として数える（候補で二重に数えない）。

- `VW_OBS_RECORD` の列: `CANDIDATES_TEXT`（候補の名前を「・」でつないだもの。個体はその名前、分類はいちばん下の名前）、`CANDIDATE_COUNT`（候補の数。候補のない記録は 0）、`CANDIDATE_STATE`（**未決着**: 種別がまだ候補の上、**決着**: 同定で種別がどれかの候補かその下になった、**候補外**: 同定で候補にない種別になった。候補のない記録は空）。決め方はプラグインの `core/obs/candidates.py` の `candidate_state` と同じ。同定・統合で決まった記録の候補はプラグインが消すので、ふつうは未決着
- `VW_OBS_CANDIDATE`: 候補 1 つ = 1 行。「あさぎり型の可能性がある記録」はカテゴリ `CANDIDATE_NAME`（か `CANDIDATE_KIND`）で数え、同定で種別が決まった記録の候補はプラグインが消すので、出るのはまだ決まっていない記録の候補（`CANDIDATE_STATE` はほぼ未決着）。候補をまたいで足すと同じ記録を二重に数えるので、候補 1 つに絞るか、記録の数は `VW_OBS_RECORD` で数える
- 候補の分類は分類 ID（`CLASS_ID`）で `TBL_TAXONOMY` の今のパスを引く（分類の名前を変えても合う。分類 ID のない候補は書いてあるパス）
- 作り直し: `TBL_OBSERVATION` に `KIND_CANDIDATES` を足してから（`create_tables.py` をもう一度実行し、観測記録のサービスを公開し直す）。`VW_OBS_RECORD` は列が増えるので消して作り直し、ジオデータベースに登録し直す。`VW_OBS_CANDIDATE` は新しく作る（ほかのビューは流し直すだけ）

## 組織の列を足す

2026-12-02 tsudo:「OBS_Record のビューに、所属組織の列がほしい」。`VW_OBS_RECORD` に記録の組織、`VW_OBS_THING` に最後の記録の組織の列を足した（組織台帳: [docs/features/organizations.md](features/organizations.md)）。2026-12-03 tsudo:「個体IDが空で、分類ID？だけのときに組織が出ない？」→ 確認カードで「分類を 4 段目に足す」。フォームの「組織」とビューの両方に分類の段を足した。

### 決め方

プラグインの記録のフォームの「組織」と同じ（`core/organizations.py` の `resolve`。[観測記録の組織](features/organizations.md#観測記録の組織記録対象物個体分類)）。見た日時（画像の撮像日時、なければ記録した日時）に有効な紐付け（`TBL_ORG_LINK`）のうち、次の最初に当たる段のもの:

1. 記録そのもの（`ITEM_TYPE` = `observation`、`ITEM_ID` = `OBS_ID`。「この記録だけ…」で付けた例外）
2. その記録の対象物（`thing`、`OBJECT_ID`）
3. その記録の既知の個体（`member`、記録の `MEMBER_ID`）
4. その記録の分類（`class`、2026-12-03）: 記録の種別（`KIND`）の分類か、その上位の分類のうち、いちばん近いもの。紐付けの `ITEM_ID`（分類 ID）で `TBL_TAXONOMY` の `PATH` を引き、種別がそのパスと同じか、その下（`パス > …`）の記録に当てる。個体を 1 つずつ登録しない分類（航空機の型・車両など）の記録向け

- 有効 = 「いつから」（`START_AT`）が空かその後、かつ「いつまで」（`END_AT`）が空かその日のうち。群を移った艦は、画像の日によって前の群・新しい群に分かれる
- 関係（所属・使用・関連・関与）は問わない（フォームの「組織」と同じ）。地名・建物の紐付けは記録の組織にしない（地名の「拠点」は場所の組織）
- 個体に紐付けがあれば、その分類の組織より先（ほかの組織に移った個体は分類の組織にならない）。1 つの分類を複数の組織が使っていれば、組織名が「A、B」と並ぶ
- 同じ段に組織が 2 つ以上あれば、`ORG_NAME` は名前の順に「、」でつなぎ、`ORG_ID` はその最初の組織
- `ROOT_ORG_LABEL`: いちばん上の組織（`PARENT_ID` をたどった先。「海軍 ▸ 艦隊 ▸ 護衛隊群」の「海軍」）。上位が空・自分・台帳にない組織は自分がいちばん上。組織 ID は大文字・小文字を区別しない（プラグインと同じ）
- 台帳から消した組織は、名前の代わりに組織 ID が出る
- `ORG_FROM` は記録・対象物・個体・分類のどれから来たか（組織なしは空）
- 分類の段は、共有の分類体系（`TBL_TAXONOMY`）の `CLASS_ID` が入っているときだけ効く（分類 ID の列を足す前の分類は、`class_ids.py` で入れる）。プラグインだけで分類体系を持っている（設定ファイル・ローカル）ときは、ビューには分類の段の組織が出ない
- 古い記録は `MEMBER_ID` が空のことがある（2026-12-01 より前の記録）。空だと個体からの組織が付かないので、`tools/arcgis/class_ids.py`（[既存の記録に分類 ID を入れる](arcgis-setup.md#既存の記録に分類-id-を入れる)。個体 ID も入る）で埋めておく。プラグインのフォームは対象物の名前から個体を引くので、埋める前はフォームとビューで違って見える

### 本番での適用手順（ビューの作り直し）

2026-12-02 の手順（下）をもう済ませていれば、2026-12-03 の分類の段は列を変えないので、`dashboard_views_oracle.sql` の全体を流し直すだけでよい（登録・権限・Web レイヤーはそのまま）。

列を足したビューは、ジオデータベースに登録し直す（登録の情報は `CREATE OR REPLACE VIEW` では変わらず、登録だけを外すこともできない。Esri の勧めは、ビューを消して作り直し、登録し直す）。登録し直すのは列が増えた `VW_OBS_RECORD` と `VW_OBS_THING` の 2 本。ほかのビューは流し直すだけでよい。

1. 前提を確かめる: `TBL_ORGANIZATION`・`TBL_ORG_LINK` があり、`TBL_OBSERVATION` に `MEMBER_ID`、`TBL_TAXONOMY` に `CLASS_ID` がある（組織台帳・分類 ID を入れたときに `create_tables.py` をもう一度実行していれば済んでいる。まだなら、サービスを止めて `create_tables.py` を実行し、編集用の `MIKAGE` サービスを上書き公開する）
2. 開発用のデータベースで、ファイル全体を流して確かめる。`SELECT ORG_FROM, ORG_LABEL, COUNT(*) FROM VW_OBS_RECORD GROUP BY ORG_FROM, ORG_LABEL` で件数を見て、何件かをプラグインの記録のフォームの「組織」と突き合わせる
3. 本番: ダッシュボード用のサービス（例 `MIKAGE_DASHBOARD`）を止める
4. ArcGIS Pro でデータ所有者として接続し、カタログで `VW_OBS_THING`、`VW_OBS_RECORD` の順に削除する（ビューと登録が消える）。この 2 本を読むほかのビューは、次の手順まで無効（INVALID）になる
5. SQL*Plus か SQL Developer で `dashboard_views_oracle.sql` の全体を流す（上から順に作る。ほかのビューは `CREATE OR REPLACE` で作り直され、有効に戻る）
6. 無効なビューが残っていないか見る: `SELECT OBJECT_NAME, STATUS FROM USER_OBJECTS WHERE OBJECT_TYPE = 'VIEW' AND OBJECT_NAME LIKE 'VW\_%' ESCAPE '\'`（すべて `VALID`）
7. 消した 2 本に権限を付け直す: `GRANT SELECT ON VW_OBS_RECORD TO MIKAGE_VIEWER; GRANT SELECT ON VW_OBS_THING TO MIKAGE_VIEWER;`（`CREATE OR REPLACE` だけのビューの権限は残る。閲覧する人に組織の表の権限は要らない）
8. ArcGIS Pro で 2 本を「ジオデータベースに登録」する（ObjectID は `OBJECTID`、ポイント、`TBL_OBSERVATION` と同じ座標系）
9. ダッシュボード用の地図で 2 つのレイヤーのデータ ソースを付け直し（地図のレイヤーの順は変えない）、Web レイヤーを上書きしてサービスを起動する。今のダッシュボードは列を足しただけなのでそのまま動く。組織の要素は上の O1・O2 の「組織」の行のとおりに足す

- 重さ: 紐付けの表から記録を `OBS_ID`・`OBJECT_ID`・`MEMBER_ID`・`KIND`（どれも属性インデックスあり）で引くので、記録の数より紐付けの数に比例する。分類の下の記録は種別の前方一致（`LIKE 'パス > %'`）で引く。組織の木（`CONNECT BY`）は問い合わせのたびにたどる（組織は数百の想定）

## ビュー（`tools/arcgis/dashboard_views_oracle.sql`）

上の 3 本はほかのビューの土台も兼ねるので、ファイルの順に作る（ファイルもその順）。

| ビュー | 1 行は | 形状 | 元のテーブル | 足した主な列 | 使うダッシュボード |
| --- | --- | --- | --- | --- | --- |
| `VW_PLAN_HISTORY` | 出力履歴の 1 行 | ポリゴン | `TBL_REQUEST_HISTORY`・`TBL_REQUEST_SHOT`・`TBL_REQUEST_GROUP` | `PLAN_STATE`（撮像予定ドックと同じ状態）・`IN_PLAN`・`DAY_OFFSET`（0 = 今日）・`GROUP_LABEL`・`TOP_GROUP`（チームのいちばん上の親チーム。親を 4 段までたどる。2026-12-05。チームは `TEAM_ID` で引いたいまの名前: 改名しても、前の履歴が別のチームに分かれない。2026-12-25）・`PASS_TIME` | P1・P2 |
| `VW_PLAN_REQUEST_DAY` | 依頼 × 対象日 | なし | `VW_PLAN_HISTORY` | その日のいちばん良い `PLAN_STATE`・`CAPTURED`・行数・`SYSTEMS`・`TOP_GROUP` | P1・P2 |
| `VW_PLAN_SHOT` | 撮像（ファイルの 1 行） | ポリゴン | `TBL_REQUEST_SHOT`・`TBL_REQUEST_HISTORY` | `QUOTA_STATE`（撮像済み・見込み・未撮像・不採用）・`SENSOR_LABEL` | P1・P3 |
| `VW_PLAN_QUOTA_USAGE` | 年間上限の行（今年度） | なし | `TBL_IMAGING_QUOTA`・`VW_PLAN_SHOT` | `CONSUMED`・`PENDING_SCENES`・`REMAINING`・`USED_PCT`・`YEAR_PCT`・`PACE`・`RUNS_OUT_DATE`・`QUOTA_STATE` | P3 |
| `VW_PLAN_QUOTA_MONTH` | 年間上限 × 今年度の月 | なし | `VW_PLAN_QUOTA_USAGE`・`VW_PLAN_SHOT` | `USED_SCENES`・`CUM_CONSUMED`（累計）・`PACE_LINE` | P3 |
| `VW_PLAN_FIXED_POINT` | 有効な定点の依頼 | ポリゴン | `TBL_IMAGING_REQUEST`・`VW_PLAN_HISTORY`・`TBL_REQUEST_GROUP` | `LAST_CAPTURED_DATE`・`EVERY_DAYS`・`LATE_TURNS`・`GAP_CLASS`・直近 30 日の日数・`TOP_GROUP` | P4 |
| `VW_OBS_RECORD` | 削除していない観測記録 | ポイント | `TBL_OBSERVATION`・`TBL_NAMED_AREA`・`TBL_ORG_LINK`・`TBL_ORGANIZATION`・`TBL_TAXONOMY` | `ROOT_KIND`・`KIND_2`・`LEAF_KIND`・`SEEN_AT`・`SEEN_DATE`・`SEEN_MONTH`・`DAYS_AGO`・`PLACE_LABEL`・`PLACE_STATE`・`UNSEEN_REASON`・`LOOKED`・`SATELLITE`・`SATELLITE_LABEL`（空なら「（衛星不明）」）・`QUANTITY`（見えた対象物の数。空は 1、消失・不可は 0）・`ABSENCE`（いない記録の 消失・不在。在・不可は空）・`SOURCE`・`SOURCE_LABEL`（AI から取り込んだ記録は「AI検出」「外部AI」、ほかの判読システムから取り込んだ記録は「外部判読」、ほかは「人」）・`AI_LAYER`・`AI_RESULT_ID`・`AI_SCORE`・`AI_MODEL`・`AI_DETECTED_AT`・`AI_CONTINUATION`・`REVIEW_STATE`・`REVIEW_LABEL`（確認の状態。空なら「確認済み」）・`SUBMITTED`（作業中は 0）・`ORG_ID`・`ORG_NAME`・`ORG_LABEL`（記録の組織。空なら「（組織なし）」）・`ROOT_ORG_LABEL`（そのいちばん上の組織）・`ORG_FROM`（記録・対象物・個体・分類）・`CANDIDATES_TEXT`・`CANDIDATE_COUNT`・`CANDIDATE_STATE`（候補の種別。[候補の種別](#候補の種別)） | O1・O2・O3・N1・N2・N3 |
| `VW_OBS_THING` | 対象物（`OBJECT_ID`） | ポイント（最後の記録） | `VW_OBS_RECORD` | `THING_NAME`・`LAST_SEEN_AT`・`FIRST_SEEN_AT`・`SEEN_COUNT`・`IMAGE_COUNT`・`IN_LAST_MONTH`・`AGE_CLASS`・`LAST_NAMED_AREA_OBJECTID`・`LAST_UNSEEN_AT`・`LAST_UNSEEN_REASON`・`UNSEEN_COUNT`・`LAST_QUANTITY`・`MAX_QUANTITY`・`LAST_ORG_ID`・`LAST_ORG_NAME`・`LAST_ORG_LABEL`・`LAST_ROOT_ORG_LABEL`（最後の記録の組織） | O1 |
| `VW_OBS_IMAGE_WORK` | 分担の 1 行 | なし | `TBL_ASSIGNMENT`・`VW_OBS_RECORD`・`TBL_OBSERVATION_AREA` | `MY_RECORDS`・`IMAGE_RECORDS`・`UNSEEN_AREAS`・`SATELLITE`（その画像の記録・不可範囲の衛星名）・`HOURS`・`DONE_EMPTY` | O3 |
| `VW_ALERT_LOG` | 通報記録の 1 行 | なし | `TBL_ALERT_LOG`・`VW_OBS_RECORD` | 通報した記録の地名・対象物・分類、`REPORTED_DATE`・`DAYS_AGO`・`MANUAL_LABEL` | N2 |
| `VW_NAMED_AREA_WEEK` | 地名 × 7 日の区間（直近 26） | なし | `TBL_NAMED_AREA`・`VW_OBS_RECORD` | `RECORDS`（`USUAL_RECORDS`・`SURGE_RECORDS` に分けたものも）・`THINGS`・`QUANTITY_TOTAL`（数量の合計）・`NORMAL`・`UPPER_LINE`・`CHANGE`・`SCORE`・`TREND_CLASS`・`WEEK_START_DATE` | N1・N2 |
| `VW_NAMED_AREA_THING` | 地名 × 対象物 | ポイント（その地名での最後の記録） | `VW_OBS_RECORD`・`VW_OBS_THING`・`TBL_NAMED_AREA` | ここで `FIRST_SEEN_AT`・`LAST_SEEN_AT`・`SEEN_COUNT`・`SEEN_DAYS`、`WHERE_NOW`・`THING_LAST_PLACE`・`LAST_QUANTITY` | N2 |
| `VW_NAMED_AREA_STATUS` | 地名 | ポリゴン | `TBL_NAMED_AREA`・上の 3 本・`VW_OBS_THING` | `PLACE_LABEL`（地名（管理番号））・`LAST_7D`・`NORMAL_7D`・`CHANGE_7D`・`TREND_SCORE`・`TREND_CLASS`・`RECORDS_30D`・`THINGS_30D`・`TOP_KIND_30D`・`THINGS_LAST_HERE`・`ALERTS_30D`・`QUANTITY_7D`・`QUANTITY_30D`・`QUANTITY_LAST_HERE`（数量の合計） | N1・N2・N3 |
| `VW_OBS_PART` | 削除していない記録の可動部 | なし（テーブル） | `TBL_OBS_PART`・`VW_OBS_RECORD` | `PART_ID`・`PART_NAME`・`PART_STATE`・`STATE_LABEL`・`PART_ANGLE`（対象物の前から時計回り）・`ANGLE_LABEL`（「右 30°」）・`PART_VALUE`・`PART_POS`（移動部品のレール上の位置 %）・`POS_LABEL`（「65%」）・`PREV_STATE`・`STATE_CHANGED`・`CHANGE_LABEL`・`PREV_ANGLE`・`TURN_DEG`・`PREV_POS`・`MOVE_PCT`・`IS_LATEST`、記録の対象物・分類・見た日時・地名 | O4 |
| `VW_NAMED_AREA_INOUT` | 画像 × 地名（記録の `NAMED_AREA_OBJECTID`）× 種別 | なし | `VW_OBS_RECORD`・`TBL_NAMED_AREA` | `THIS_AREA_RECORDS`・`OTHER_AREA_RECORDS`・`NO_AREA_RECORDS`・`ALL_RECORDS`（この地名の中・ほかの地名の中・地名なし・全体の件数）と、同じ 4 つの数量の合計（`…_QUANTITY`）、`PLACE_LABEL`・`AREA_USE`・`ACTIVE`・`IMAGE_ID`・`IMAGE_NAME`・`IMAGE_TIME`・`SATELLITE_LABEL`・`ROOT_KIND`・`KIND_2`・`LEAF_KIND`・`SEEN_DATE`・`SEEN_MONTH`・`DAYS_AGO` | N2 |
| `VW_OBS_CANDIDATE` | 削除していない記録の候補の種別の 1 つ | なし（テーブル） | `TBL_OBSERVATION`・`TBL_TAXONOMY`・`VW_OBS_RECORD` | `CANDIDATE_NO`・`CANDIDATE_KIND`（候補の分類の今のパス）・`CANDIDATE_CLASS_ID`・`CANDIDATE_MEMBER`・`CANDIDATE_NAME`・`CANDIDATE_STATE`、記録の対象物・分類・画像・見た日時・地名・確認の状態 | （まだ構成案なし） |

色・透明度の列（`PLAN_COLOR`・`QUOTA_COLOR`・`GAP_COLOR`・`PLACE_COLOR`・`FADE_PCT`・`AGE_COLOR`・`TREND_COLOR`・`STATE_COLOR`）は上の表に入れず、[色・透明度の列](#色透明度の列)の表にまとめた。

作りの決まり:

- 形状のあるビューは、形状と同じテーブルの `OBJECTID` をそのまま使う（ArcGIS の決まり）。形状のないビューも元の行の `OBJECTID` から作るので、重ならず、データが増えても変わらない。`VW_NAMED_AREA_INOUT` だけは行の通し番号（元の行の `OBJECTID` からは 32 ビットに収まる重ならない番号を作れないため）で、記録が増えると変わる。集計には使わないので、ダッシュボードの表示は変わらない。`VW_OBS_CANDIDATE` は記録の `OBJECTID` × 10 + 候補の順（記録の `OBJECTID` が 2 億を超えるまで 32 ビットに収まる）
- 状態の決め方はプラグインのコードに合わせる（撮像予定は `core/request/store.py` の `state_of`、年間上限は `core/request/quota.py` の `shot_state`・`usage_of`、見た日時は `core/obs/flows.py` の `time_key`）。プラグインの決め方を変えたら、ビューも合わせる
- 色は `'#rrggbb'` の文字で、プラグインの画面と同じ色はプラグインのコードに合わせる（撮像予定ドックの `STATE_COLORS`、可動部の `color_of`、地名の `area_color`）。テストがプラグインの色と照合する
- 文字の列は Oracle のジオデータベースの既定で NVARCHAR2 なので、文字の定数と混ぜる CASE・LISTAGG では `TO_CHAR` で揃える（ORA-12704 を避けるため。データベースの文字コードが AL32UTF8 の前提）
- テスト（`mikage/tests/test_dashboard_views.py`）: ビューの順・名前・`OBJECTID` と形状の決まりを確かめ、sqlglot があれば 16 本を Oracle の構文で解析して、読む列がすべて `tools/arcgis/mikage_schema.py`（README のテーブル定義）か先に作ったビューにあることを照合する。プラグインの属性が変わったときの食い違いはここで分かる。本物の Oracle での実行はまだ（2026-11-18）

## 色・透明度の列

2026-12-03 tsudo:「ダッシュボードで可視化するとき、透明度とか色？を属性から接続して公開すれば変えられるじゃん？ そのための属性をビューに追加してもいいかなと思った」。地図・リスト・表・インジケーターが同じ列を指すだけで同じ色になるよう、色と古さの透明度をビューの列にした。Web マップで状態ごとの色を手で付ける手間がなくなり、プラグインの画面の色ともそろう。

- 色（`…_COLOR`）: `'#rrggbb'` の文字。ArcGIS Pro の「属性による色」と、Dashboards のリスト・テーブル・インジケーターの Arcade の書式設定にそのまま渡せる
- 透明度（`FADE_PCT`）: 0〜100（0 がくっきり）。古さで 4 段（1 か月以内 0・1〜3 か月前 30・3〜12 か月前 60・1 年以上前 80。O1 の `AGE_CLASS` と同じ区切り）。Map Viewer・Pro の「属性で透明度を変える」に使う

| ビュー | 列 | 値 |
| --- | --- | --- |
| `VW_PLAN_HISTORY`・`VW_PLAN_REQUEST_DAY` | `PLAN_COLOR` | `PLAN_STATE` の色（撮像予定ドックと同じ）: 採用 `#16a34a`・不明 `#2563eb`・不採用 `#dc2626`・見送り `#9ca3af`・要求外 `#7c3aed` |
| `VW_PLAN_QUOTA_USAGE` | `QUOTA_COLOR` | `QUOTA_STATE` の色: 上限超過 `#dc2626`・残りわずか `#ea580c`・ペース超過 `#ca8a04`・順調 `#16a34a`・上限なし `#9ca3af` |
| `VW_PLAN_FIXED_POINT` | `GAP_COLOR` | `GAP_CLASS` の色: 間隔どおり `#16a34a`・1〜2 回分あき `#d97706`・3 回分以上あき `#dc2626`・まだ撮れていない `#7c3aed` |
| `VW_OBS_RECORD` | `PLACE_COLOR` | 記録の地名の色。プラグインの地名の色（`core/named_areas.py` の `area_color`）と同じく、地名の `COLOR`、なければ地域のカテゴリー（`TBL_AREA_CATEGORY`）の色、なければその上位のカテゴリーを順にたどって最初の色、なければ既定 `#0ea5e9`。地名のない記録は空。色は台帳に書いたまま（`#rrggbb`・`#rgb`・`#rrggbbaa` か色の名前） |
| `VW_OBS_RECORD` | `FADE_PCT` | 見た日の古さの透明度 |
| `VW_OBS_THING` | `AGE_COLOR`・`FADE_PCT` | `AGE_CLASS` の色（1 か月以内 `#16a34a`・1〜3 か月前 `#ca8a04`・3〜12 か月前 `#ea580c`・1 年以上前 `#8d6e63`）と、最後の記録の古さの透明度 |
| `VW_NAMED_AREA_THING` | `FADE_PCT` | その地名での最後の記録の古さの透明度 |
| `VW_NAMED_AREA_STATUS` | `PLACE_COLOR`・`TREND_COLOR` | 地名の色（上と同じ決め方）と、`TREND_CLASS` の色（急に増えた `#dc2626`・急に減った `#2563eb`・平常 `#9ca3af`・記録なしは空） |
| `VW_OBS_PART` | `STATE_COLOR` | 状態の色。プラグインの「可動部の状態」と同じ（`core/obs/parts.py` の `color_of`）: 記録の個体（`MEMBER_ID`）が自分の平面図を持てばその平面図（2026-12-23）、なければ記録の分類（なければいちばん近い上の分類）の平面図にその可動部・状態があれば、平面図で付けた色、なければ決まった状態の色（開 `#2f9e44`・閉 `#868e96` など）、なければ状態の並び順の既定の色（5 つ目まで）、なければ `#6b7280`。平面図にない状態は決まった状態の色か `#6b7280`。状態の記録なしは空 |

足していないもの:

- 大分類の色: プラグインは設定の分類の並びで色を回すので、ビューでは同じ色を出せない。大分類は数が少ないので、Web マップの個別値（`ROOT_KIND`）で付ける
- 組織の色: 組織台帳（`TBL_ORGANIZATION`）に色の列がない
- 確度の色: 設定ファイル（`confidences`）にあり、ビューからは読めない
- ダッシュボードの系列グラフの色は列から取れない（系列ごとに手で付ける）。同じ色にするなら上の表の値を使う

### 地図を色の列で塗る

色の列でそのまま塗るのは、ArcGIS Pro で「属性による色」を付けたレイヤーを Web レイヤーとして共有する方法。

1. ArcGIS Pro でビューのレイヤーを単一シンボル（か個別値）にし、シンボルの色のプロパティを属性に接続して `PLAN_COLOR` などを選ぶ（マップのプロパティで「シンボル プロパティの接続を許可」をオンにしておく）。式は Arcade にする
2. Web レイヤーとして共有するとき、すべてのクライアントと互換性のあるシンボルにする設定をオフにする（オンだと単純なシンボルに置き換わり、色がなくなる）
3. 新しい Map Viewer と Dashboards の地図で、行ごとの色で描かれる。Map Viewer Classic は描けない。凡例は色ごとに分かれない（地図の横に凡例のテキストを置く）

- Esri の説明では、Web のフィーチャ レイヤーでの属性による色に Enterprise 11.2 で直った不具合がある。11.3 なら描ける見込みだが、本物のサーバーではまだ試していない（2026-12-03）。描けないときは個別値（`PLAN_STATE` など）で塗り、色を上の表の値に合わせる
- 透明度だけなら Pro を使わずに Map Viewer でできる: スタイルのオプションの「Transparency by attribute（属性による透過表示）」をオンにし、属性に `FADE_PCT` を選ぶ。スライダーの両端を 0 と 80、透過表示の範囲を 0%〜80% にすると、値がそのまま透明度になる（ヒートマップなど使えないスタイルもある）。Pro なら「属性によるシンボルの変更」の透過表示で同じ
- 色と透明度を 1 つの式で（Pro の属性による色は透明度を色の文字の最後の 2 桁で受ける）:

```
// 地名の色を、古い記録ほど薄く（#rrggbb に透明度の 2 桁を足す。色の名前などはそのまま）
var a = Decode($feature.FADE_PCT, 30, 'B3', 60, '66', 80, '33', 'FF');
var c = $feature.PLACE_COLOR;
return IIF(Count(c) == 7 && Left(c, 1) == '#', c + a, c);
```

### リスト・テーブル・インジケーターの色

Dashboards の要素の「詳細な書式設定」（Arcade）で、行の値（`$datapoint`）の色の列を返す。Esri の説明で書式設定ができるのはリスト・インジケーター・テーブルで、色は `#rrggbb` などの文字で受ける（2026-12-03 に Esri のヘルプで確認。式の画面で一度試してから使う）。

```
// テーブル（O4 いまの一覧）: 状態のセルを状態の色で塗る
return {
  cells: {
    STATE_LABEL: { displayText: $datapoint.STATE_LABEL, backgroundColor: $datapoint.STATE_COLOR, textColor: '#ffffff' }
  }
}
```

```
// リスト（P4 あいている順）: 行の頭の印を GAP_COLOR に。行のテンプレートに <span style="color:{expression/mark}">●</span>
return { attributes: { mark: $datapoint.GAP_COLOR } }
```

```
// インジケーター（N2 直近 7 日の記録）: 数字の色を TREND_COLOR に（記録なし・空なら既定の色）
return { middleTextColor: DefaultValue($datapoint.TREND_COLOR, ''), attributes: {} }
```

### 本番での適用手順（ビューの作り直し）

[組織の列を足す](#組織の列を足す)と同じ手順で、列が増えた 9 本を登録し直す。ほかのビュー（`VW_PLAN_SHOT`・`VW_PLAN_QUOTA_MONTH`・`VW_OBS_IMAGE_WORK`・`VW_ALERT_LOG`・`VW_NAMED_AREA_WEEK`）は流し直すだけでよい。

1. 前提を確かめる: `TBL_AREA_CATEGORY` があり、`TBL_NAMED_AREA` に `COLOR`・`CATEGORY_ID`、`TBL_TAXONOMY` と `TBL_TAXONOMY_MEMBER` に `PART_PLAN`、`TBL_OBS_PART` に `PART_POS` がある（なければ、サービスを止めて `create_tables.py` をもう一度実行し、編集用の `MIKAGE` サービスを上書き公開する）
2. 開発用のデータベースで、ファイル全体を流して確かめる。`SELECT PLACE_STATE, PLACE_COLOR, COUNT(*) FROM VW_OBS_RECORD GROUP BY PLACE_STATE, PLACE_COLOR` と `SELECT PART_NAME, STATE_LABEL, STATE_COLOR, COUNT(*) FROM VW_OBS_PART GROUP BY PART_NAME, STATE_LABEL, STATE_COLOR` を見て、プラグインの地名の色・「可動部の状態」の色と突き合わせる
3. 本番: ダッシュボード用のサービス（例 `MIKAGE_DASHBOARD`）を止める
4. ArcGIS Pro でデータ所有者として接続し、カタログで 9 本を作った順の逆に削除する: `VW_OBS_PART`・`VW_NAMED_AREA_STATUS`・`VW_NAMED_AREA_THING`・`VW_OBS_THING`・`VW_OBS_RECORD`・`VW_PLAN_FIXED_POINT`・`VW_PLAN_QUOTA_USAGE`・`VW_PLAN_REQUEST_DAY`・`VW_PLAN_HISTORY`
5. `dashboard_views_oracle.sql` の全体を流し、無効なビューが残っていないか見る（[組織の列を足す](#組織の列を足す)の手順 6 の SQL。すべて `VALID`）
6. 消した 9 本に `GRANT SELECT ON … TO MIKAGE_VIEWER` を付け直す（閲覧する人に `TBL_AREA_CATEGORY`・`TBL_TAXONOMY`・`TBL_TAXONOMY_MEMBER` の権限は要らない）
7. ArcGIS Pro で 9 本を「ジオデータベースに登録」する（ObjectID は `OBJECTID`。形状のあるビューは元のテーブルと同じ形状の種類・座標系: `VW_PLAN_HISTORY`・`VW_PLAN_FIXED_POINT`・`VW_NAMED_AREA_STATUS` はポリゴン、`VW_OBS_RECORD`・`VW_OBS_THING`・`VW_NAMED_AREA_THING` はポイント、ほかの 3 本は形状なし）
8. ダッシュボード用の地図でレイヤーのデータ ソースを付け直し（地図のレイヤーの順は変えない）、色を使うレイヤーは[上](#地図を色の列で塗る)のとおりに塗り直して、Web レイヤーを上書きしてサービスを起動する。今のダッシュボードは列を足しただけなのでそのまま動く

- 重さ: 地名の色はカテゴリーの木（数十〜数百の想定）を問い合わせのたびにたどる。可動部の色は平面図のある分類（数十の想定）の JSON を問い合わせのたびに読む（Oracle 19c の `JSON_TABLE`）
- 色を変えたいとき: 色はビューの SQL に書いてある。プラグインの色を変えたらビューも合わせる（テストが知らせる）。地名・カテゴリー・平面図の色は台帳を直せばすぐ変わる

## 作り方と試す順番

試す順番は P1 → O1 → P3 を勧める。P1 は手順書の案の改良で導入がいちばん軽く、O1 は観測記録ドックからなくなった対象物の一覧の代わりにすぐなり、P3 はプラグインの外では見られない数字（年間の残り）を管理者に届けられる。地名系は N3 で地名が付いているのを確かめてから N1・N2 へ（属性ルールの前の記録にフィールド演算をかけていないと、地名ごとの件数が少なく出る）。

1. 開発用のデータベースで、データ所有者（例 `MIKAGE`）として `dashboard_views_oracle.sql` を流す（SQL*Plus か SQL Developer。何度流してもよい）
2. 各ビューを `SELECT * FROM VW_PLAN_QUOTA_USAGE` などで開き、プラグインの「撮像予定」ドック・「年間撮像上限」の画面・観測記録の行の「流れ」と数が合うか見る。地名系は、プラグインの「データ分析」で観測記録と地名を `NAMED_AREA_OBJECTID` = `OBJECTID` で結合した件数と比べる
3. 閲覧用のロールに `GRANT SELECT ON VW_… TO MIKAGE_VIEWER` を付ける（ファイルの先頭のコメント）
4. ArcGIS Pro で所有者として接続し、各ビューを「ジオデータベースに登録」する（ObjectID は `OBJECTID`。形状のあるビューは元のテーブルと同じ形状の種類・座標系）
5. ビューだけを入れた地図を別のサービス（例 `MIKAGE_DASHBOARD`、参照で公開、フィーチャ アクセスは Query だけ）として公開する。編集用の `MIKAGE` サービスには入れない（`publish_service.py` がレイヤー番号を一覧の順に固定しているため）
6. Map Viewer で Web マップを作り（色は上の各案のとおり）、Dashboards で要素を置く。レイヤーの更新間隔は 5〜10 分
7. 統合データ分析（ブラウザ）の SQL・ダッシュボードでも読むときは、設定ファイルの `analysisTables` にこのサービスの URL（例 `…/MIKAGE_DASHBOARD/FeatureServer`）を書く。ビューはレイヤーの名前（`VW_OBS_RECORD` など）の表になる（[そのほかの表（ビューなど）](features/analysis.md#そのほかの表ビューなど)）

注意:

- 前提: Oracle 19c 以降（`LISTAGG(DISTINCT …)`・`TO_DATE(… DEFAULT NULL ON CONVERSION ERROR)` を使う）、データベースの文字コードは AL32UTF8、サービスの日付のタイムゾーンは既定の UTC
- ビューは問い合わせのたびに計算する。使う結合キー（`REQ_ID`・`SHOT_ID`・`TARGET_DAY`・`OBJECT_ID`・`IMAGE_ID`・`OBS_ID`・`NAMED_AREA_OBJECTID`）には `create_tables.py` が属性インデックスを張ってある。記録が数十万件を超えて `VW_OBS_THING`・`VW_NAMED_AREA_STATUS` が重くなったら、または閲覧する人が多い（数十人が開いたままにする）なら、マテリアライズド ビュー（10〜15 分ごとに更新）に切り替える。閲覧のたびに全件を集計しなくなる
- `NAMED_AREA_OBJECTID` の属性は要る（`create_tables.py` をもう一度実行すると足される）。属性ルールをまだ入れていなければ値が空なので、地名の列は空、地名系のビューは「記録なし」になる
- 元のテーブルを形状なしで作った場合（出力履歴など）は、そのビューの `SHAPE` の行を消す
