# 設定ファイルの書き方

設定ファイル（config.json）の項目の一覧と書き方。（[README](../../README.md) から機能ごとに分けた説明。）

## 設定ファイルの書き方

プラグインが読む設定ファイル（`config.json`）の書き方。ビューアの `config.json` と共用できるが、プラグインだけの項目・読み方の違いが増えたので、**プラグインが実際に読む項目**をここにまとめる（`mikage/core/config.py` の `KEYS` と各項目の読み込み処理が元）。各機能の細かい動きは、表の「詳しく」の節を参照。Esri 側に作るテーブル・属性の一覧は [Esri 側のテーブル定義](esri-tables.md#esri-側のテーブル定義)。

### 設定ファイル作成ツール（`tools/config_builder.html`）

ブラウザで開くだけで使える設定ファイルの作成・編集ツール（サーバー・ネットワーク・インストール不要、閉じたネットワークでも動く）。

- 左の項目を選んで入力すると、右に `config.json` ができていく。「config.json を保存」で書き出し、プラグインのメニュー「設定…」で読み込む
- 「開く…」で既存の設定ファイル（JSONC も可）を読み込んで直せる。保存するとコメントは消える。プラグインが読まない項目（ビューアだけの項目）はそのまま残す
- JSON を手で書かずに入れられる。Esri のレイヤー・テーブルを指す項目（`URL` か `{ "url", "fields", "where", … }`）は URL の欄に入れ、属性名・絞り込み・その項目だけの設定（分担の `mode`、確認の表の `clusterMeters` など）は「属性名・絞り込み・他の設定」を開いて入れる。URL だけなら文字列、ほかも入れればオブジェクトで書き出す。`true`・`false`・名前の配列の項目（`preload` など）は「すべて／なし／選択」とチェック、`"auto"`・数・`false` の項目（`rasterSpeed.gdalThreads` など）は選択と数の欄、文字か行の配列の項目（通報のヘッダーなど）は複数行の欄で入れる
- 項目が並ぶ設定は表で入れる（画像カタログの `columns`・`imagePatterns`、通報の書式の `fields`・`columns`、諸元の項目 `specFields`、作業レイヤーの雛形の `fields`、センサーの `modes`、確度 `confidences`、衛星カタログの `defaults`、日次出力の値の読み替え `values` など）。行は ↑↓ で並べ替え、めったに使わない設定は行の「詳細」に入れる。名前だけの行は文字、ほかも入れた行はオブジェクトで書き出す。表にないキーは、そのまま残して行の下に名前を出す
- 分類体系（`observationVocabulary.taxonomy`）は木で入れる。▸ で開閉し、「＋ 下に分類」で下の段を足す。分類 ID・下の段の名前・既知の個体・諸元・写真・活動などは分類の「詳細」に入れる。名前だけの分類は文字で書き出す。平面図（`plan`）はプラグインの「分類体系」の画面で描くので、ここでは JSON のまま見せて残す
- 画像ごとの補正（`enhance`）は補正の名前のチェックと値の欄で入れる（値 1 つの補正は数で書き出す）。色の項目は色の選択と文字の欄で入れる
- 欄の形と違う値を読み込んだときは、その欄を JSON のまま見せて値は壊さない（保存した補正の手順 `{ "version", "ops" }` を `enhance` に書いた場合など）
- 「確認」に、この設定ファイルを QGIS で読んだときにプラグインの「設定…」が知らせる問題をすべて出す（必須の項目・URL とレイヤーの形・属性名・数の範囲・使用不可のキー・ほかの項目との食い違いなど）。プラグインが黙って無視する値（型の違い・`null`）と、属性名などの大文字・小文字の違いなども出す。サーバーやファイルを開かないと分からないこと（レイヤーに属性がない・スキーマのファイルがないなど）は出ないので、QGIS で読み込んで確かめる
- 撮像依頼の日次出力（`requestExports`、オーダー用ファイル）: CSV の列（`columns`）を表で、JSON の JSON Schema（`x-source` など）を木で組める。システムから受け取ったスキーマを読み込んで `x-source` を書き添え、`.schema.json` として保存もできる。架空の依頼 2 件での出力の見本と、スキーマでの検査結果を出す
  - 項目ごとに「既定値」（`default`。値が空のときに書く。必須の項目に）と固定値（`const`）を指定できる。配列は JSON で書く（`[]`・`[""]`・`["On"]`）。型が `string` の固定値・既定値は書いたとおりの文字（`001` も `001`）
  - 管理番号・識別番号（`managementNo`・`identificationNo`）、衛星シリーズ配下の衛星の配列（`seriesSatellites`）、範囲の中央の GeoJSON（`centerGeojson`）、軌道から出した撮像（`passTime`・`passOffNadir`・`passIncidence`・`passDirection`・`passLookSide`・前後の傾き `passSquint`）、まとめた依頼（`mergedIds`・`mergedNames`・`mergedCount`）、1 日に何回も撮る依頼の何回目か（`occurrence`・回つきの ID `occurrenceId`・`timesMin`・`timesMax`）、出力の行の外部連携ID（`linkId`）、広い範囲を分担したショットの番号・数・割合（`shareNo`・`shareCount`・`shareCoverage`）とその回で撮れる範囲の割合（`coverage`）。数値の書式（`%03d`・`%.1f` など）の書き方は [docs/imaging-requests.md](../imaging-requests.md) の「8.6 数値の書式」
- 入力途中の内容はブラウザに残り、次に開いたときに「再開」で続けられる
- MIKAGE の zip にも同梱する（2026-12-27。`mikage/web/config_builder.html`）。ポータルの[開発者グループ](#設定ファイルの配布configitem)のメンバーには、メニューに「設定ファイル作成ツール…」が出る。そこから開くと、ポータルで配布中の設定ファイルが入った状態で始まり、「公開…」で全員に配れる。ファイルから直接開いたときは「公開…」は出ず、保存だけ
- 項目の役割・選択肢はプラグインの定数の写し。プラグインを変えたら `python3 -m mikage.tests.test_config_builder` で更新する（テストが食い違いを見つける）。確認も同じで、プラグインに確認を足したら作成ツールにも足す（`SPEC` の欄の印か `check`）。テストが、例の設定を 1 か所ずつ変えて両方の答えを比べ、作成ツールだけが黙る所を見つける

### 衛星・センサー編集ツール（`tools/satellite_editor.html`）

衛星カタログ（`satelliteCatalogs`）・センサーモード（`sensorCatalogs`）・衛星とモードの紐付け（`satelliteModes`）・衛星名の対応表（`satelliteAliases`）・年間撮像上限（`requestStores[].quotas`）・地上局と処理の工程（`groundStations`）の Esri のテーブルを、衛星ごとにまとめて直すツール。ブラウザで開くだけで使える（インストール不要、閉じたネットワークでも動く）。書き込みはすぐテーブルに入り、プラグインは次に読んだとき（撮像計画の「最新を取得」・QGIS の再起動）から使う。

- **使い方**: 「設定ファイルを開く…」でプラグインの設定ファイル（JSONC も可）を選ぶ（画面に落としてもよい）。どのテーブルのどの属性を使うかは設定ファイルの `url`・`fields`・`where` のとおり。次からは「前回の設定ファイルで開く」でも開ける（サインインはブラウザに控えない）
- **衛星の一覧**（左）: 衛星名・ID・シリーズ・センサー・別名で絞り込み。モード・別名の数、TLE がない・不正・14 日以上古い、`where` に合わない（プラグインが使わない）行を印で出す
- **衛星**: 役割ごとの入力欄（属性名・単位・空のときの既定つき）と、`fields` にない属性（「その他の属性」）。衛星 ID（`SAT_ID`）は見るだけで、追加すると付く（ほかの衛星と同じ番号のときは知らせ、振り直せる）。TLE は 2 行（名前の行つき 3 行も可）を貼り付ければ `tle1`・`tle2`（か `tle`）に分け、空の衛星名・ID に名前の行・衛星番号を入れる。チェックサム・文字数・衛星番号を確かめ、元期・傾斜角・周期を出す。「複製して追加…」で名前・ID・TLE のほかを写した新しい衛星（モードの紐付けと、その衛星だけの地上局も同じ）。新しい行には `where` の「属性 = 値」を最初から入れる（プラグインが使う行になるように）。設定ファイルに `classification` があり、`fields` に `securityLevel`・`securityCategory` があれば、[機密区分](operations.md#1-件ごとの機密区分)を選び、情報の種類にチェックを付けられる（一覧にも札が出る）
- **センサー（撮像モード）**: その衛星が使うセンサーのモードの一覧と追加・編集・削除。どのセンサーを使うかはプラグインと同じ決まり（衛星の `sensor`、なければシリーズ、なければ衛星名と同じ名前のセンサー）。シリーズで共有するセンサーは「ほかに n 機が使う」と出す。モード名・既定モード（ほかのモードの既定の印は外す）など。センサー名を変えると、同じセンサーのほかのモードと、そのセンサーを使う衛星の `sensor` もまとめて変えるか聞く
- **モードの紐付け**（設定ファイルに [`satelliteModes`](../features/plan.md#衛星とモードの紐付けsatellitemodes) があるとき）: 紐付けた衛星は、センサー名ではなく紐付けたモードだけを使う（一覧に「モード 2（紐付け）」）。紐付けていない衛星は上のまま。衛星とモードは名前で選び、表には ID で入る
  - 「モードを選択して紐付け…」: 全部のモードから使うものにチェックを付け、この衛星の既定を選ぶ。ID がまだない行には番号を振る。衛星の `sensor` が空なら、いまのセンサー名（なければ衛星名）を入れる（年間撮像上限・障害情報はこの名前で照合するため）
  - 「＋ モードを追加」: 紐付けのある衛星では、足したモードをそのまま紐付ける。「解除」は紐付けの行だけを消し、ほかに使う衛星がなければモードの行も消すか聞く。「紐付けを解除…」はセンサー名で決まるモードに戻す
  - 「1 行に統合…」（中身がすべて同じモードの行が 2 つ以上あるとき。衛星の画面と、設定ファイルを開いた直後の画面）: 1 行だけ残し、使っていた衛星をその行と、その衛星のほかのモードに紐付けてから、残りの行を消す。どの衛星のモード・既定も変わらない。モード名か諸元が 1 つでも違う行はまとめない。設定ファイルに書いたモード（`sensors`）を使う衛星はまとめられない
- **別名**: その衛星の対応表の行の追加・編集・削除。どの衛星の行かは衛星 ID（`SAT_ID`）で決め、空なら書いてある衛星名か ID で。保存すると衛星 ID も入る。ほかの衛星の名前・別名と重なるとき・衛星自身の名前のときは注意を出す。衛星名・ID を変えると、対応表と、衛星 ID のない障害情報（`satelliteOutages`）の衛星名もいっしょに変えるか聞く
- **年間撮像上限**（設定ファイルの `requestStores[].quotas` があるとき）: その衛星の撮像を数える上限の行（センサー名、センサーがなければ衛星名・ID で一致。モードが空なら全モード）の一覧と追加・編集・削除。年の始まりの月（1〜12）・当初の消費枚数と数え始める日（当初の消費枚数を入れると、空なら今日を入れる。日は日本時間）。どの衛星にも合わないセンサー・その衛星にないモード・同じセンサーとモードの 2 行目は注意を出す（2 行目は保存しない）。センサー名・衛星名を変えると、上限の行のセンサーもいっしょに変えるか聞く（チームの配分は上限を `QUOTA_ID` で指すので、付いてくる）。消費・残り・数えない画像はプラグインの「年間撮像上限…」で見る
- **下ろせる地上局**（設定ファイルに [`groundStations`](../features/plan.md#入手時間の試算groundstations) があるとき）: その衛星が使う地上局と受信の分。ふだんは発注先のシステムの地上局で、「この衛星のみ地上局を選択…」でチェックを付けると、その衛星は選んだ地上局だけを使う（はじめはシステムと同じものにチェック）。「システムと同じに戻す…」で元に戻す。TLE のない衛星には、撮像から受信までの分（標準・長め）の欄も出る。どちらにも地上局がない衛星は一覧に「地上局なし」
- **地上局**（左上の「地上局」）: 地上局の一覧と追加・編集・削除。位置は緯度・経度の度で入れる（「35.15, 140.3」の貼り付けも可）。下の「システムごとの下ろせる地上局」で、`requestExports` の `system` ごとに選ぶ。地上局を消すと、その紐付けと、その地上局だけの工程もいっしょに消す
- **処理の工程**（左上の「処理の工程」）: 受信から登録までの工程（順番・対象・標準と長めの分・稼働時間・統計の出典）の一覧と追加・編集・複製・削除。対象の衛星・地上局は名前で選び、表には ID で入る。同じ工程名で対象の違う行を足すと、いちばん細かい行が使われる。通らない衛星・システムは標準 0 分の行を足す。同じ工程名と同じ対象の 2 行目は保存しない
- **削除**: 衛星を消すと、その衛星だけが使うセンサーモードと、モードの紐付け、その衛星だけの地上局と工程、別名もいっしょに消す（年間撮像上限の行はセンサーのものなので残す）（確かめる画面に一覧）。ほかの衛星も使うモード（シリーズで共有・紐付け）・同じ名前のほかの行が使う別名は残す。モードを消すと、そのモードの紐付けの行も消す（使う衛星を確かめる画面に出す）。設定ファイルに書いたモード（`sensors`）はここでは消さない
- **紐付けのない行**: どの衛星にも使われないセンサーモードと、衛星かモードのない紐付け、カタログにない衛星名の別名、どの衛星にも合わない年間撮像上限、なくなった衛星・地上局を指す地上局の紐付けと工程（消した衛星の残り・打ち間違い）を一覧にして直す・消す
- **作成者・更新者**: 右上の「作業者」の名前を `editTracking` の属性（既定 `CREATED_USER`・`UPDATED_USER`、日時も）に入れる。プラグインは Windows のユーザー名（環境変数 `USERNAME`）を入れるので、同じ名前を入れる（`editTracking.user` があればその名前）。テーブルにない属性は書かない。`timeZone`・`timeZones` の決まりがあるテーブルの日時はプラグインと同じに換算する
- **ほかの人の変更**: 保存の前に行を読み直し、読み込んでからほかの人が変えていれば、変わった属性を出して「上書き」「最新を取得」を選ぶ
- **サインイン**: 設定ファイルの [`signIn`](#サインインsignin) が `iwa` のサーバーは、ポータルの generateToken をブラウザの Windows のサインインで呼んで、聞かずにトークンを取る（ポータルの CORS で、このページの置き場所から資格情報つきの要求を許していること。`file://` で開いたページの送り元は `null` なので、許されないときは社内の Web サーバーに置く）。取れないときと `iwa` 以外のサーバーは、トークンを求められたときに出る画面で、ユーザー名とパスワード（サーバー・ポータルの generateToken）・トークンの貼り付け（`saml` のときの既定）・ブラウザの資格情報。トークンとパスワードは控えない（ページを閉じれば消える）
- **サーバーの準備**: テーブルのサービスで編集（作成・更新・削除）を許す。ブラウザから直接 ArcGIS REST（`query`・`applyEdits`）を呼ぶので、サーバーの CORS（許可するオリジン。既定はすべて）でこのページからの要求を断っていないこと。`tools/arcgis/create_tables.py` はこれらのテーブルにも作成者・更新者の属性を足し、`--grant-edit` で編集の権限を付ける
- 役割の一覧はプラグインの定数の写し。プラグインを変えたら `python3 -m mikage.tests.test_satellite_editor` で更新する（テストが食い違いを見つける）

### 統合データ分析（mikage-analysis）

管理しているデータを QGIS の外のブラウザで分析するツールは、別のリポジトリ [mikage-analysis](https://github.com/Tosei-sudo/mikage-analysis) にある（2026-12-06。データのつながりのネットワーク図は `tools/data_network.html` からそちらに移した）。プラグインの設定ファイルをそのまま読み、テーブルは読むだけ。

- **表の定義の受け渡し**: mikage-analysis は MIKAGE の表・属性名・役割・型と紐付けの種類の値を、`tools/arcgis/export_schema.py` の出力（JSON）で知る。テーブルの定義（`tools/arcgis/mikage_schema.py`）や紐付けの種類を変えたら、mikage-analysis で `npm run sync-schema -- <このリポジトリのフォルダ>` を実行して取り込む（mikage-analysis のテストが食い違いを見つける）
- **サインイン・サーバー**: [衛星・センサー編集ツール](#衛星センサー編集ツールtoolssatellite_editorhtml)と同じ（`signIn`・CORS）。読むだけなので、閲覧の権限でよい
- **背景地図**: `baseMaps` の地図を使う。表と同じく MIKAGE を通して読むので、地図のサーバーの CORS の設定は要らない（通すのは `baseMaps` の地図とそのスタイルが名指す読み先だけ）

### 読み込みと基本の決まり

- 指定: メニュー「プラグイン」→「MIKAGE」→「設定…」で、設定ファイルのパスか URL を選んで「読み込み」。問題があれば一覧に出る。指定がなければプラグインのフォルダに同梱の `config.json`（または `config.jsonc`）を読む（[設定ファイルを同梱して配る](install.md#設定ファイルを同梱して配る)、固定するなら [`--lock-config`](install.md#同梱の設定ファイルに固定する--lock-config)）
- 形式: UTF-8 の JSON。コメント（`//`・`/* */`）と末尾のカンマも可（JSONC）。いちばん外はオブジェクト
- URL の設定ファイルを取得できなかったとき（一時的な通信障害など）は、最後に読めた内容（プロファイルに控え）で動き、「前回読めた設定で動作中」と問題の一覧に出す。控えがなければ既定の設定。「読み込み」を続けて押したときは最後の 1 回の結果だけを使う
- URL の答えが設定ファイルでなかったとき（サインインの Web ページ、ArcGIS の `{"error": …}`。どちらも HTTP 200 で届くことがある）も、取得できなかったときと同じ扱い（2026-12-27 から。それまでは「何も書いていない設定」として読み、控えも上書きしていた）
- ポータルのアイテムから配るには [`configItem`](#設定ファイルの配布configitem)
- 知らない項目は無視する（ビューアだけの項目があってもよい）。項目の値が誤っていればその項目（配列なら誤った要素だけ）を既定に戻し、理由を問題の一覧に出す。設定ファイルが壊れていてもプラグインは起動する
- 相対パス・相対 URL（`./`・`../`）は設定ファイルの場所が基準（`layers`・`baseMaps`・`movingFeeds`・`aiModels` など）
- `label`（画面に出す名前）は省略可。省略すると「カタログ 1」のような名前

多くのサービスの項目に共通する書き方:

| 項目 | 内容 |
| --- | --- |
| `label` | 一覧・メニューに出す名前 |
| `url` | ArcGIS のレイヤーかテーブルの URL（`…/FeatureServer/0` など） |
| `fields` | `{ 役割: 属性名 }`。属性名は英数字と `_`。書かない役割は既定の属性名（既定のある項目）か、使わない |
| `where` | 対象を絞る SQL の条件（任意） |
| `timeZone`・`serviceTimeZone` | そのサービスの日時の本当のタイムゾーン（[日時のタイムゾーン](operations.md#日時のタイムゾーンtimezonetimezones)） |

サーバーへのサインインはサービスの項目には書かない（`token` は使わない。書いてあると問題の一覧に出して無視する）。サーバーのドメインごとに [`signIn`](#サインインsignin) で決める。

### サインイン（`signIn`）

サーバーへのサインインの仕方を、サーバーのドメインごとに決める（2026-11-26。設定ファイルの `token` はこのとき廃止）。

```jsonc
"signIn": [
  // AD 認証のポータル（IIS の Windows 認証、Web 層の認証）。連携したサーバーとホストされたサービスにも、ポータルのトークンで入る
  { "method": "iwa", "portal": "https://gis.example.co.jp/portal", "domains": ["*.gis.example.co.jp"], "label": "社内ポータル" },
  // SAML・OIDC のポータル（ポータル層の認証）。ポータルに登録したアプリのクライアント ID
  { "method": "saml", "portal": "https://map.example.com/portal", "clientId": "AbC123" },
  // サインインしないサーバー
  { "method": "none", "domains": ["open.example.org"] }
]
```

| キー | 内容 |
| --- | --- |
| `method` | `iwa`（統合 Windows 認証）・`saml`（SAML・OIDC を OAuth2 で）・`none`（サインインなし）。必須 |
| `portal` | ポータルの URL（`https://…/portal` など）。`iwa`・`saml` で必須。そのホストは書かなくても `domains` に入る |
| `domains` | この決まりを使うサーバーのホスト名の配列。`gis.example.co.jp`（そのホストだけ）か `*.example.co.jp`（その下のホストすべて。`example.co.jp` そのものは含まない）。`none` は必須 |
| `clientId` | `saml` だけ（必須）。ポータルに登録したアプリのクライアント ID |
| `label` | 「設定…」・点検に出す名前（既定は最初のドメイン） |

- **どれを使うか**: 要求ごとに URL のホストで決める。ホスト名そのものが `*.` より、長い `*.` が短い `*.` より優先。同じドメインを 2 つの決まりに書いたら前のものを使う（問題の一覧に出す）
- **`iwa`**: ポータルの generateToken を、PC の Windows のサインイン（Kerberos・NTLM）で呼んでトークンを取り、そのドメインのサービスへの要求に付ける。ポータル自身のページ（`…/portal/sharing/rest/…`）には Windows のサインインで入る。地図に足したレイヤー（QGIS が読む）には、プラグインが作る QGIS の認証設定「MIKAGE: label（統合 Windows 認証）」（API ヘッダー）でトークンを付ける（トークンが変わるたびに書き直し、プラグインを止めるとトークンを消す。作るときに QGIS のマスターパスワードが要る。作れなくてもプラグイン自身の読み書きは動く）。トークンはプロジェクト・レイヤーのソースには入れない。切れる少し前と、サーバーに断られたとき（498・499）に取り直す。Windows でだけ使える（ほかの OS では [E204](error-codes.md)）。ポータルの Web Adaptor で Windows 認証を有効にし、ポータルの利用者が AD のアカウントであること
- **`saml`**: ポータルの OAuth2 を使う QGIS の認証設定（「MIKAGE: label」）をプラグインが作り、そのドメインのサービスに使う。初回はブラウザーが開き、いつもの SAML のサインイン。ポータルにアプリを登録し（コンテンツ → 新しいアイテム → アプリケーション → その他のアプリケーション → 登録）、リダイレクト URI に `http://127.0.0.1:7070/` を入れて、クライアント ID を `clientId` に書く
- **`none`**: 何も付けない（ドメインが `iwa`・`saml` の `*.` に入るが、サインインしないサーバー）
- **転送（リダイレクト）されたとき**（2026-12-17）: サーバーが要求を別のホストへ転送しても、プラグインの要求は、トークン（`iwa`）・認証設定（`saml`・各自が選んだもの）を**転送先のホストには付けない**。転送先には、そのホストの決まり（`signIn` のドメインに入っていればそのトークン、なければサインインなし）で要求し直す。同じホストの中の転送（`http` から `https` へ送り直すサーバーも）にはそのまま付ける。別のホストへの転送は 5 回まで（超えたら [E104](error-codes.md)）。それまでは、転送先がどのホストでも最初の要求のヘッダーごと送り直していたので、ドメインのサーバーが外のホストへ転送するとトークンがそのホストに渡っていた。2026-12-18（#544）から、サーバー処理の通信と、物体検出・文章の手伝いのモデルのダウンロードも同じ決まり（認証設定と `Authorization` のヘッダーは同じホストにだけ）。レイヤーごとのトークン（フォームの `token`）も、307・308 で別のホストへ送り直すときは外す。地図に足したレイヤーを QGIS 自身が読む要求は QGIS の動きのまま
- **`signIn` にないサーバー**: 各自が「設定…」の表でサービスごとに選んだ QGIS の認証設定を使う（`signIn` のドメインのサービスはその表で「設定ファイル（…）」と出て、選べない）
- **確かめる**: 「設定…」の「サインイン」の行に決まりごとの状態とサインインした利用者（`iwa` はポータルの `community/self`）。「再確認」でトークンを取り直す。「接続と表の点検」の一番上にも出る。サインインできないときのエラーコードは [E201〜E204](error-codes.md)
- 記録者・作成者と更新者（`editTracking`）の利用者名は、これまでどおり Windows のユーザー名（`USERNAME`）。担当のグループ（`roleGroups`）には、サインインしたポータルの利用者として参加する
- 撮像の予定の自動追跡（`tools/follow_requests.py`、Windows のタスク スケジューラー）は `iwa` を使える。`saml` は使えない（`--user`・`--credential` のトークンなら使える）
- 練習モード: 本番の設定ファイルから何かを読むとき（`fromProduction`・本番の画像カタログ）は、本番の `signIn` も使う

### 設定ファイルの配布（`configItem`）

設定ファイルを ArcGIS のポータルのアイテム 1 つに置き、全員の MIKAGE がそこから読む（2026-12-27、tsudo「ポータル側に管理を任せられることはどんどん任せていこうと思っていて」）。設定を変えるたびに zip を配り直さなくてよい。

```jsonc
"configItem": {
  "group": "0a1b2c…",   // 開発者グループの ID（グループのページの URL の id=）
  "id": "3d4e5f…"       // アイテムの ID。最初の「公開」で作成ツールが入れる
  // "portal": "https://gis.example/portal"   // 書かなければ signIn のポータル
}
```

| キー | 内容 |
| --- | --- |
| `group` | 公開できる人のグループ（開発者グループ）の ID。メンバーにだけ、メニューの「設定ファイル作成ツール…」と、統合データ分析の[ログ分析](operations.md#ログ分析統合データ分析)が出る |
| `id` | 設定ファイルを置いたアイテムの ID。書かない間は、配布はまだ始まっていない（同梱か、各自が指定した設定ファイルで動く） |
| `portal` | ポータルの URL。省略すると [`signIn`](#サインインsignin) の `iwa` か `saml` の最初のもの |

- **読む順**: ポータルの最新 → この PC の控え（前に読めた版） → 手元の設定ファイル（同梱か、「設定…」で指定したもの）。手元の設定ファイルで動くのは、控えがまだないときだけ。手元の設定ファイルは、ポータルの場所を知るためにいつも読む
- **始めるとき**: 起動時にポータルを確かめ、新しい版があれば（60 秒以内に届けば）そのまま読み直す（「新しい版に更新（…）」）。起動は待たせない
- **作業中**: 1 時間ごとに確かめる。新しい版があれば知らせるだけで、反映は次の起動（「新しい版あり（…）。次の起動で反映」）。すぐ使うなら「今すぐ読み込み」（入力中の内容と一覧は消える）
- **読み直したあとの画像**: 画像カタログの一覧は残り、その画像も新しい設定（`imagePatterns`・`fields` など）で開く。[新着画像](../features/images.md#新着画像ブラウザ)のカードも、画像ファイルを新しい設定で探し直す（開いたままのページは開き直す）。一覧の列の見出しは、次に検索したときに変わる
- **ポータルに届かないとき**: 控えで動き続ける。知らせは出さず、「設定…」の設定ファイルの行にだけ出す
- **採らない版**: 設定ファイルとして読めない版と、この PC より新しい MIKAGE が要る版（公開のときに指定）。前の版のまま動き、理由をメッセージバーに出す
- **どの指定でも同じ**: 同梱（[`--lock-config`](install.md#同梱の設定ファイルに固定する--lock-config) も）・共有フォルダ・URL のどの設定ファイルに書いても働く。ポータルの版に書いた `configItem` は、さらにたどらない（アイテムから別のアイテムへは移らない）
- **付属ファイル**: `schema` に相対パスで書いた JSON Schema は、公開のとき設定ファイルといっしょにアイテムに入る。画像・モデルなどほかの相対パスは、手元の設定ファイルの場所が基準（これまでどおり）
- **QGIS を使わない道具**（定期照合・観測記録の取り込み）も、同じ順で読む（控えはそれぞれの `--folder` の `portal_config/`）
- **練習モード**ではポータルを確かめない
- `token` は公開できない（アイテムにも控えにも残さない）
- 前の版の MIKAGE は `configItem` を知らない項目として無視し、手元の設定ファイルで動く

**公開**（開発者グループの人）: メニュー「設定ファイル作成ツール…」→ 直す →「公開…」。今の版との違い、「確認」の問題、「点検」（この設定で各サービスにつながるか）を見て、変更のメモを書いて公開する。ほかの人が先に公開していたら、上書きせずに知らせる。「前の版に戻す…」で前の 10 版から選ぶと、その内容が入り、もう一度「公開…」すると新しい版として配られる。公開は[監査ログ](operations.md#監査ログauditlog)に残る（種類 `config`、`publish`）。

**開発者グループ**: ポータルで、招待した人だけのグループとして作る。作るときに「グループのメンバーが更新できるアイテム」を「すべてのアイテム」にする（ポータルの管理者など、更新機能を持つグループを作る権限が要る。招待か承認で入るグループでだけ選べて、あとからは変えられない）。設定ファイルには、全員の PC で起動するプログラム（`externalApps`・`spatialEtl.python`）も書けるので、公開できる人をこのグループに絞る。自分で参加できる担当「管理者」のグループは使わない。はじめて配布するときの手順は[ポータルから配布を始める](install.md#ポータルから配布を始めるconfigitem)。

**アイテム**: 名前「MIKAGE 設定ファイル」、種類は Code Sample（ポータル 11.3 は `.json` をそのまま置けないため zip）。中は、今の版と前の 10 版の `config.json`・付属ファイル・公開した人・日時・変更のメモ。組織の人が読めるように共有し、開発者グループに共有する（最初の公開で自動）。手で入れ替えない。

### 最小の例

```jsonc
{
  // 画像カタログ（必須なのは url・fields.source）
  "imageCatalogs": [
    { "label": "衛星画像", "url": "https://gis.example/arcgis/rest/services/Catalog/FeatureServer/0",
      "fields": { "id": "IMG_ID", "acquired": "ACQ_TIME", "sensor": "SENSOR", "source": "PATH" } }
  ],
  // 衛星（TLE）。撮像計画に必要
  "satelliteCatalogs": [
    { "label": "衛星", "url": "https://gis.example/arcgis/rest/services/Sat/FeatureServer/0",
      "fields": { "name": "NAME", "tle1": "TLE1", "tle2": "TLE2", "swath": "SWATH_KM" } }
  ],
  // 観測記録を Esri に保存（書かなければローカルの GeoPackage だけ）
  "observationStores": [
    { "label": "共有の観測記録", "url": "https://gis.example/arcgis/rest/services/Obs/FeatureServer/0" }
  ]
}
```

Esri のサービスにつなぐ項目（画像カタログ・衛星・観測記録・撮像依頼・通報・分担・イベントなど）がそろった例は、モックサーバーが書き出す `scripts/mock_esri/data/config.mock.jsonc`（`python3 scripts/mock_esri/mock_esri.py config`、[Esri なしで試す](../../README.md#esri-なしで試すモックサーバー)）。撮像依頼の例は [docs/request-samples/config.sample.jsonc](../request-samples/config.sample.jsonc)。

### 項目の一覧

いずれも省略可。省略時は「既定」の列のとおり。

#### サインイン

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `signIn` | 配列 | サーバーのドメインごとのサインインの仕方。`method`（`iwa`・`saml`・`none`）・`portal`・`domains`・`clientId`（`saml`）・`label` | なし（各自が「設定…」の表で選ぶ QGIS の認証設定） | [サインイン](#サインインsignin) |
| `configItem` | オブジェクト | 設定ファイルをポータルのアイテムから配る。`group`（公開できる開発者グループの ID）・`id`（アイテムの ID）・`portal`（省略すると `signIn` のポータル） | なし（手元の設定ファイルだけ） | [設定ファイルの配布](#設定ファイルの配布configitem) |

#### 画像カタログ・通知・画像

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `imageCatalogs` | 配列 | `url`（必須）、`imageFiles`（`false` で画像ファイルのないカタログ: 「開く」の代わりに「ファイルなしで記録」、`source` 不要。既定 `true`）、`mode`（出すモード。`production` 本番だけ（既定）・`training` 練習モードだけ（本番では判読練習の指導者にだけ「（練習用）」で出す）・`both` 両方）、`group`（同じカタログの版（画像あり版・画像なし版など）に同じ名前。プルダウンで 1 つにまとめ、同じ画像 ID の画像を 1 行に。`fields.id` が必要）、`crossSearch`（`false` で「すべてのカタログ」の検索に含めない。既定 `true`）、`fields`（`source` 必須。ほかに `id`・`acquired`・`registered`・`systemRegistered`・`sensor`・`angle`・`azimuth`・`securityLevel`・`securityCategory`（画像ごとの[機密区分](operations.md#1-件ごとの機密区分)と情報の種類の属性）・`keywords`（フリーワード検索の属性）。`source`・`keywords` は配列で複数可）、`labels`（役割ごとの列見出し）、`columns`（追加の列。属性名か `{ "field", "label" }`）、`where`、`maxResults`（検索と「続きを読む」で 1 回に読む件数。既定 500、最大 5000）、`securityLevel`（カタログの機密のフィールドの[対比表](operations.md#外部の画像カタログの対比表): `rules` は `{ field, match, level, categories }` の配列、`default` は値のない画像の区分）、`angleKind`（`offNadir`・`incidence`・`elevation`）、`orbitHeight`（km、既定 600）、`azimuthRules`（方位角の調整）、`imagePatterns`、`thumbnail`（新着画像のカードのサムネイルのアドレスのパターン）、`footprintLayers`（カードに出す写っている地物のレイヤー）、`timeZone` | なし | [画像カタログ](../features/images.md#画像カタログ) |
| `azimuthRules`（`imageCatalogs` の中） | 配列 | `{ "field", "match", "use", "add" }`。カタログの方位角が正しくない画像の手当て。`field`（省くとセンサー）の値が `match`（`*` 可）の画像は、`use: false` で方位角を使わず、`add` で角度（度）を足す。上から順に見て最初に当たった行 | なし（カタログの値のまま） | [方位角の調整](../features/images.md#方位角の調整azimuthrules) |
| `imagePatterns`（`imageCatalogs` の中） | オブジェクト・文字列・配列 | `{ "センサー名": "正規表現" か [ … ], "*": … }`。フォルダのレコードから開く画像を選ぶ | ふつうの画像ファイル | [フォルダのレコードの画像](../features/images.md#フォルダのレコードの画像imagepatterns) |
| `thumbnail`（`imageCatalogs` の中） | 文字列かオブジェクト | サムネイルのアドレスのパターン（`{id}`・`{acquired:%Y%m%d}`・`{attr.属性名}`・`{bbox}`・`{ur.lat}` など）か `{ "url", "width", "height" }` | なし（フットプリントの形） | [サムネイル](../features/images.md#サムネイルimagecatalogsthumbnail) |
| `footprintLayers`（`imageCatalogs` の中） | 配列 | `{ "label", "url", "fields", "format", "where", "max", "background" }`。フットプリントと重なる地物の名前をカードに（1 件 1 行、`background` で行の背景色を属性から） | なし | [写っている地物](../features/images.md#写っている地物imagecatalogsfootprintlayers) |
| `pathMappings` | 配列 | `prefix`（レコードのパスの先頭）、`label`、`url`（同じフォルダの http(s)。なければ各自が PC のフォルダを選ぶ）。または `pattern`（正規表現）・`to`（読み替え先。`$1` などがグループ）で先に試す読み替え（なければ元のパス）。読み替えに `overviewsBeside: true` で、そこで見つかった画像のピラミッドを画像の隣に置く（共有フォルダ向け）。`localCopy: true` / `false` で、そこで見つかった大きな画像を場所によらず手元にコピーする / しない | なし | [パスの読み替え](../features/images.md#パスの読み替えpathmappings) |
| `overviews` | `false` かオブジェクト | `enabled`、`resampling`（`AVERAGE` など）、`minSize`、`compress`（`DEFLATE` など）、`location`（`auto`: 書ければ画像の隣、`cache`: キャッシュのフォルダ、`temp`: 一時フォルダ。QGIS を閉じたら消す）、`scope`（`all`: QGIS に追加したローカル画像すべて、`catalog`: カタログなどから開いたものだけ）、`cacheFolder`（空ならプロファイルの中）、`tempFolder`（`temp` のときのフォルダ。空なら `%TEMP%\MIKAGE\overviews`。どちらのフォルダにも `%LOCALAPPDATA%` などの環境変数を書ける）、`threads`（作成に使うコア数。0 = 半分）、`check`（すでにあるピラミッドを開くたびに点検し、壊れていればピラミッドなしで表示して作り直す。既定 `true`。`overviews` が `false` でも点検） | 作る（`auto`・`all`）・点検する | [ピラミッドの自動作成](../features/images.md#ピラミッドovrの自動作成overviews) |
| `localCopy` | `false` かオブジェクト | `enabled`、`minMB`（この大きさ以上の画像。0 ですべて）、`location`（`temp`: QGIS を閉じたら消す、`cache`: 次回も使う）、`folder`（空なら `%TEMP%\MIKAGE\copies`・`%LOCALAPPDATA%\MIKAGE\copies`。環境変数を書ける）、`maxGB`（コピーの合計の上限。使っていないものから消す。COG も含む）、`cog`（描画の遅い形式の大きな画像を裏で COG に変換して表示する）、`cogMinMB`（COG にする画像の最小の大きさ。画素の MB）。ネットワーク上のフォルダの大きな画像を裏で手元の PC にコピーし、手元から表示する | コピーする（300 MB 以上・`temp`・30 GB）。COG にする（300 MB 以上） | [手元にコピーして見る](../features/images.md#手元にコピーして見るlocalcopy)・[裏で COG に変換](../features/images.md#裏で-cog-に変換して描画を速くするlocalcopycog) |
| `rasterSpeed` | `false` かオブジェクト | `gdalThreads`（`"auto"` = コア数 − 1・数・`false`）、`gdalCacheMB`（`"auto"` = RAM の 10 %・最大 2048・数・`false`）、`qgisSettings`（QGIS のオプションの遅い値を 1 回だけ直す）、`zoomInFrom`（拡大時の補間（Lagrange）を始める倍率。1 以上の数、`enabled` に関係なく効く）、`coarserLevel`（縮小表示で、画面の画素のこの倍まで粗いピラミッドの段を読む。1 以上の数、1 で GDAL の選択のまま）、`gdalWarp`（地図と座標系の違う画像を GDAL で地図の座標系に置き直して描く。`false` で QGIS の再投影）、`surround`（地図の周囲の画像と背景地図を先に描き、パン中も見せる。`false` で離すまで空白）、`smooth`（縮小・拡大した画像を、画面の 1 画素に入る画素すべてから計算してなめらかに描く。`false` で画素を 1 つ選ぶ）、`smoothTurn`（地図を回したとき、カタログなどから開いた画像をなめらかに回す。`false` で QGIS の描画）、`partsFirst`（ピラミッドのない大きな画像を、粗い絵から順に部分ごとに出す。`false` で全部読み終えてから）、`cleaning`（画像補正の「[クリーニング（光学）](../features/enhance.md#クリーニング光学)」を使えるようにする。`false` で全員の画面から外し、オンにしてあった画像もふつうに描く。`enabled` に関係なく効く） | 使う（`auto`・`auto`・`true`・`1.5`・`2`・`true`・`true`・`true`・`true`・`true`・`true`） | [地図の描画を速くする設定](../features/images.md#地図の描画を速くする設定rasterspeed) |
| `complexImages` | `"dB"`・`"amplitude"`・`false` | SICD（I・Q のバンド）や複素数の画素の画像を振幅で表示。`"dB"` は 20·log10(振幅)、`false` で QGIS のまま | `"dB"` | [複素 SAR 画像の表示](../features/images.md#複素-sar-画像sicdの表示compleximages) |
| `externalApps` | 配列 | `{ "label", "path" }`（`path` 必須。ソフトの実行ファイル。`%ProgramFiles%` などの環境変数を書ける）。画像のファイルのフルパスを第 1 引数で渡して起動する（画像カタログの「その他」・右クリック、ラスターレイヤーの右クリック、メニュー「外部ソフトで開く…」）。画像カタログの「開き方と表示」に「〇〇 と連携」（開いた画像を自動で渡す。標準はオフ、各自で選ぶ）も出る | なし（どこにも出さない） | [外部ソフトで開く](../features/images.md#外部ソフトで開くexternalapps) |
| `imageRules` | 配列 | `match`（ファイル名の正規表現、必須）、`caseSensitive`、`preset`・`enhance`（補正）、`bands`、`noData`、`complexImages`（複素 SAR の表示。`"dB"`・`"amplitude"`・`false`） | なし | [画像補正](../features/enhance.md#画像補正) |
| `dem` | URL・パスかオブジェクト | クイック幾何補正と、統合データ分析の 3D マップの標高（3D マップはイメージサーバーの URL だけ）。ArcGIS のイメージサーバー（`…/ImageServer`）の URL か標高ファイルのパス、または `{ "url" か "file", "geoidHeight"（ジオイド高 m、−150〜150）, "renderingRule"（既定 `{ "rasterFunction": "None" }`）, "mosaicRule", "maxSize"（一辺の画素数、256〜16384） }` | なし（地形は補正しない。目印の点だけ。3D マップは起伏のない地面） | [クイック幾何補正](../features/enhance.md#クイック幾何補正) |
| `imageJoins` | URL かオブジェクト | 結合画像（分割シーンを 1 枚の画像にする組）を共有する Esri のテーブル（編集可、シーン 1 つで 1 行）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_IMAGE_JOIN`](esri-tables.md#tbl_image_join結合画像)） | なし（その PC だけに残す） | [結合画像](../features/images.md#結合画像結合して開くimagejoins) |
| `imageJoinRules` | URL かオブジェクト | 分割されたシーンを自動で結合画像にまとめるルールの Esri のテーブル（編集可、1 行 1 ルール）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_IMAGE_JOIN_RULE`](esri-tables.md#tbl_image_join_rule結合ルール)）。チームごとに使うルールはチームの表の `JOIN_RULES` | なし（結合ルールを使わない） | [結合ルール](../features/images.md#結合ルールimagejoinrules) |
| `imageCorrections` | URL かオブジェクト | クイック幾何補正を共有する Esri のテーブル（編集可、画像のファイル 1 つで 1 行）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_IMAGE_CORRECTION`](esri-tables.md#tbl_image_correction画像の幾何補正)） | なし（その PC だけに残す） | [クイック幾何補正](../features/enhance.md#クイック幾何補正) |

#### 撮像計画・撮像依頼

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `satelliteKinds` | 配列 | 衛星の種別（大分類）。並べた順に画面に出る。1 つずつ `name`（必須。画面の名前で依頼の種別に保存される値、16 文字まで）、`match`（衛星カタログ・センサーモードの種別の属性 `fields.kind` に当てる正規表現）、`words`（ミカゲと話す・依頼文でこの種別と読む言葉）、`daylight`（`true`: 日中のみ撮像）、`clouds`（`true`: 雲があると写らない）、`en`（英語の名前。通報の `sensorKind.en`。既定は `Optical`・`SAR`・`IR`、ほかは英数字の名前ならその名前）。`name` が `光学`・`SAR`・`IR` なら書かない項目は組み込みの値 | `光学`（日中のみ・雲で写らない）・`SAR`（夜も・雲を通す）・`IR`（夜も・雲で写らない） | [衛星の種別](../features/plan.md#衛星の種別satellitekinds) |
| `satelliteCatalogs` | 配列 | `url`（必須）、`fields`（`tle` か `tle1`＋`tle2` が必須。ほかに `name`・`id`・`maxOffNadir`・`minOffNadir`・`swath`・`length`・`lookSide`・`kind`・`scenesPerPass`・`minInterval`・`maxPerDay`・`shotsPerPass`・`series`・`leadTime`・`minSunElevation`・`maxSquint`・`sensor`・`mode`・`resolution`・`system`・`securityLevel`・`securityCategory`（衛星ごとの[機密区分](operations.md#1-件ごとの機密区分)と情報の種類）・`satId`（衛星 ID。`satelliteModes` を使うとき必須））、`defaults`（属性がないときの値。`minSunElevation` は除く: 属性がない衛星は撮像計画の太陽高度の値。`maxSquint` の既定は 0 = 真横だけ）、`swathUnit`（`km` か `m`）、`sarPattern`（SAR とみなす種別の正規表現。このカタログだけ `satelliteKinds` の SAR の `match` を置きかえる）、`where` | なし | [撮像計画](../features/plan.md#撮像計画) |
| `sensorCatalogs` | 配列 | 設定ファイルに書くなら `sensors`（`[{ "sensor", "modes": [{ "mode", "swath", … }] }]`）、テーブルなら `url` と `fields`（`sensor` 必須。`mode`・`kind`・`swath`・`minSunElevation`・`maxSquint`・`primary`・`modeId`（モード ID。`satelliteModes` を使うとき必須）など）。`swathUnit`・`sarPattern` | なし | [撮像計画](../features/plan.md#撮像計画) |
| `satelliteAliases` | オブジェクトか配列 | 衛星名の対応表（Esri のテーブル）の `url`（必須）、`fields`（`satellite` 衛星カタログの名前か ID・`alias` 画像カタログでの名前、ともに必須。`kind` その名前の画像の種別、省略可。`satId` 衛星 ID、書かなければ `SAT_ID`）、`label`・`where` | なし（名前の英数字の部分一致のみ） | [衛星名の対応表](../features/plan.md#衛星名の対応表satellitealiases) |
| `satelliteModes` | URL かオブジェクト | 衛星とモードの紐付けの Esri のテーブル（衛星 1 つとモード 1 つの組で 1 行。2026-12-25）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_SATELLITE_MODE_LINK`](esri-tables.md#tbl_satellite_mode_link衛星とモードの紐付け)）。`satelliteCatalogs` の `fields.satId` と `sensorCatalogs` の `fields.modeId` も要る | なし（どの衛星もセンサー名でモードが決まる） | [衛星とモードの紐付け](../features/plan.md#衛星とモードの紐付けsatellitemodes) |
| `satelliteOutages` | URL かオブジェクト | 衛星・システムの障害情報の Esri のテーブル（編集可、障害 1 件で 1 行。システムの受付停止・臨時の 1 日の上限も、2026-11-24）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_SATELLITE_OUTAGE`](esri-tables.md#tbl_satellite_outage衛星の障害情報)） | なし（障害を計算に入れない。メニューの「衛星・システムの障害情報…」は使用不可） | [衛星の障害情報](../features/plan.md#衛星の障害情報satelliteoutages) |
| `buildings` | URL かオブジェクト | 建物台帳（[`TBL_BUILDING`](esri-tables.md#tbl_building建物台帳)、ポリゴン、編集可）の `url`（必須）・`fields`・`where`。`changes`（変更の記録のテーブル [`TBL_BUILDING_CHANGE`](esri-tables.md#tbl_building_change建物の変更記録)、編集可）・`threeD`（3D のマルチパッチ）・`areaLinks`（建物と地名・共有の関心地域の紐付け、編集可。2026-12-03 から建物ドックの欄「地域」で足す・直す・外す）・`openings`（口のライン、編集可）はそれぞれ URL か `{ "url", "fields", "where" }`。`viewWidth`（地図にこの幅 m まで建物を出す、既定 5000、100〜50000）。`notice`（通知ドックのタブ「建物」。通報のジオフェンス `alertReports.geofences` に当たる建物だけ: `false` で使わない、秒数か `{ "seconds"（既定 60、0 は手動だけ、10 以上）, "days"（既定 30）, "states"（既定 `["建設中", "解体済み"]`）}`。`changes` とそのエディター トラッキングの作成日時が要る。`states` は通報の「抽出」に入れる建物の変化にも使う（`notice: false` でも既定の 2 つで入れる））。用途はネームドエリアの分類（`namedAreas.categories`）と同じカテゴリー。直すのは計画担当と判読担当 | なし（建物ドックは使えない） | [建物台帳](../features/buildings.md#建物台帳buildings) |
| `organizations` | URL かオブジェクト | 組織台帳（相手方の部隊・機関・企業など。[`TBL_ORGANIZATION`](esri-tables.md#tbl_organization組織台帳)、表、編集可）の `url`（必須）・`fields`・`where`。`links`（組織の紐付け [`TBL_ORG_LINK`](esri-tables.md#tbl_org_link組織の紐付け)、表、編集可）は URL か `{ "url", "fields", "where" }`。既知の個体・対象物・観測記録・地名（共有の関心地域）・建物・イベント・参考情報を組織に紐付ける（いつから・いつまでつき）。全員が直せる | なし（ドック「組織」と各画面の「組織」欄は使えない） | [組織台帳](../features/organizations.md#組織台帳organizations) |
| `sight` | オブジェクト | 見通し。`targets`（見たい点のポイントのレイヤー、編集可）は URL か `{ "url", "fields", "where" }`。`radius`（建物と口を読む半径 m、既定 300、10〜2000）。建物・3D・地名の紐付け・口は `buildings` の表を使う（既定の属性名は [`TBL_BUILDING_OPENING`](esri-tables.md#tbl_building_opening開口部) など）。口と対象は計画担当と判読担当が書く | なし（口と遮蔽物は手入力、対象はその PC にだけ） | [見通し](../features/plan.md#見通し開口部すき間から中が見える回) |
| `groundStations` | オブジェクト | 入手時間の試算の 3 つの表。地上局（[`TBL_GROUND_STATION`](esri-tables.md#tbl_ground_station地上局)、ポイント）の `url`（必須）・`fields`・`where`。`links`（下ろせる衛星・システム [`TBL_GROUND_STATION_LINK`](esri-tables.md#tbl_ground_station_link地上局の紐付け)、表）・`steps`（受信から登録までの処理の工程 [`TBL_PROCESS_STEP`](esri-tables.md#tbl_process_step処理の工程)、表）はそれぞれ URL か `{ "url", "fields", "where" }`。プラグインは読むだけで、行は[衛星・センサー編集ツール](#衛星センサー編集ツールtoolssatellite_editorhtml)で直す。前の座標の配列は使えない（2026-12-25 から） | なし（撮像計画に登録見込みを出さない。「入手時間の試算」は使用不可） | [入手時間の試算](../features/plan.md#入手時間の試算groundstations) |
| `cloudForecast` | オブジェクトか `false` | `url`（Open-Meteo 形式の API）・`file`（予報ファイル）・`folder`（いちばん新しいファイルを読む）のどれか 1 つと `label`。`false` で雲量予報を出さない | Open-Meteo | [docs/cloud-forecast-file.md](../cloud-forecast-file.md) |
| `requestStores` | 配列 | 撮像依頼台帳の `url`・`fields`・`history`（履歴テーブル）・`historyFields`・`groups`（チームのテーブル）・`groupFields`・`shots`（撮像の範囲のレイヤー）・`shotFields`・`quotas`（年間撮像上限のテーブル。`shots` も要る）・`quotaFields`・`quotaShares`（年間撮像上限のチームの配分のテーブル。`quotas` も要る）・`quotaShareFields`・`quotaShareLog`（配分の記録のテーブル）・`quotaShareLogFields`・`approvals`（撮像依頼の承認の記録のテーブル）・`approvalFields`・`catalog`・`missAfterDays`・`lookAheadDays`（残りの撮像機会を見る日数。既定 `7`、`0` で見ない）・`sameGeometry`（既定 `true`: 定点は前回と同じ撮り方を優先） | なし | [docs/imaging-requests.md](../imaging-requests.md) |
| `requestExports` | 配列 | 日次出力の衛星システムごとの `system`・`format`（`csv` など）・`satellites`・`series`・`limit`・`quota`・`orbit`（既定 `true`: 衛星の軌道でその日のパスに割り当て、撮像間隔・1 日の回数を守る）・`merge`（既定 `true`: 同じパスの連続シーンに収まる依頼を 1 行にまとめる）・`mergeMargin`（まとめるとき撮像の枠の内側に残す余裕、メートル。既定 `500`。分担の行の範囲にも使う）・`share`（既定 `true`: 1 ショットに収まらない範囲を、そのシステムのほかの衛星のパスで分担する）・`areaShape`（依頼の範囲の書き方。既定 `polygon` は範囲の形のまま、`rotatedBox` は範囲を囲む回転した最小の矩形。台帳はポリゴンのまま）・`priority`・`columns`・`folder`・`fileName`・`maxPerFile`（1 ファイルの依頼件数の上限。超えた日は分けて書き出す）・`useTime`（軌道の使用時間: `setupSeconds` 準備秒・`perPass` 1 パスの上限秒・`perDay` 1 日の上限秒。衛星ごと）・`linkIdLength`（外部連携ID の文字数、6〜32。既定 `12`）・`linkIdChars`（その文字: `base32`（既定）・`digits`・`hex`）・`timeZone`・`encoding`・`resultFile`（採否の結果ファイルの読み方: `format`・`encoding`・`delimiter`・`header`・`skipLines`・`columns`（`key`・`column`・`target`（外部連携ID は `linkId`）・`map`・`pattern`・`format`・`default`・`only`・`skip`）か JSON の `schema`（`x-target`）・`missing`・`sizeKm`・`linkDays`（外部連携ID をファイルの行の日の何日前の出力まで探すか。既定 `7`））など | なし | [docs/imaging-requests.md](../imaging-requests.md) |
| `dailyService` | オブジェクトか文字列 | `url`（Web ツール「日次の計算」の …/GPServer か …/GPServer/DailyPlan）・`use`（`server`: 撮像計画ファイル出力の部品が Web ツールで計算し、統合データ分析のページも直接呼べる。`local`: この PC で計算）・`timeoutSeconds`（1 回の計算を待つ秒数、10〜1800。既定 `180`。過ぎたらこの PC で計算）。文字列なら URL だけ（`server`） | なし（PC で計算） | [docs/daily-webtool.md](../daily-webtool.md) |


#### 観測記録・分類体系

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `observationStores` | 配列 | `url`（編集できるポイントレイヤー、必須）、`fields`（`id`・`imageId`・`imageName`・`imageTime`・`objectId`・`objectName`・`kind`・`activity`・`present`・`note`・`length`・`heading`・`width`・`pixelX`・`pixelY`・`imageFile`・`satellite`（衛星名）・`readKind`（判読の種別）・`reviewState`（確認の状態）・`unseen`・`confidence`・`recordedBy`・`updatedBy`・`created`・`updated`・`deleted`・`namedAreaObjectId`（地名の OBJECTID。Esri の属性ルールが入れ、プラグインは書かない）。既定は `OBS_ID`・`LENGTH_M`・`WIDTH_M` など）、`where`、`softDelete`（既定 `true`: 削除は印を付けるだけ）、`refreshMinutes`（ほかの人の記録を読み直す間隔（分）。なしなら画像の切り替えなどのときだけ。[読み直し](../features/observations.md#ほかの人の記録の読み直しrefreshminutes)）、`rerunRulesOnAreaChange`（`true` で、プラグインで地名・共有の関心地域の形・有効・用途を変えたあと、まわりの記録を値を変えずに更新し、Esri の属性ルール（`NAMED_AREA_OBJECTID` など）を動かす。既定 `false`。[地域を直したときに記録のルールを動かす](../arcgis-setup.md#地域を直したときに記録のルールを動かす)）、`kinds`・`activities`・`confidences`・`defaultConfidence`・`taxonomy`（この保存先の語彙）、`areas`（不可範囲・AI の誤検出のポリゴンレイヤー。URL か `{ "url", "fields", "softDelete" }`）、`taxonomyTable`（共有の分類テーブル。URL か `{ "url", "fields", "members" }`。役割は `path`・`levels`・`parentNameLevels`（[上の分類名も表示](../features/observations.md#上の分類名も表示)する階層）・`nameLabel`・`members`・`specs`・`photos`・`activities`・`plan`（可動部の平面図）・`order`、既定の属性名は `PATH`・`LEVELS`・`PARENT_NAME_LEVELS`・…・`ACTIVITIES`・`PART_PLAN`・`SORT_ORDER`。`members` は既知の個体の別名・諸元の表 [`TBL_TAXONOMY_MEMBER`](esri-tables.md#tbl_taxonomy_member分類の既知の個体)（URL か `{ "url", "fields" }`、分類のテーブルとは別に。役割は `id`・`path`・`name`・`aliases`・`specs`・`photos`・`note`・`plan`（個体の平面図）・`order`、既定の属性名は `MEMBER_ID`・`CLASS_PATH`・`MEMBER_NAME`・`ALIASES`・`SPECS`・`PHOTOS`・`NOTE`・`PART_PLAN`・`SORT_ORDER`。なければ個体は名前だけ））、`parts`（観測記録の可動部の表 [`TBL_OBS_PART`](esri-tables.md#tbl_obs_part観測記録の可動部)。URL か `{ "url", "fields" }`、記録のレイヤーとは別に。役割は `recordId`・`partId`・`name`・`state`・`angle`・`value`、既定の属性名は `OBS_ID`・`PART_ID`・`PART_NAME`・`PART_STATE`・`PART_ANGLE`・`PART_VALUE`。なければ可動部は記録しない。[可動部](../features/observations.md#可動部ハッチブームなど)）、`reviews`（観測記録の確認の表 [`TBL_OBS_REVIEW`](esri-tables.md#tbl_obs_review観測記録の確認)。URL か `{ "url", "fields", "areaWhere", "clusterMeters", "bufferMeters", "skipKinds" }`、記録のレイヤーとは別に。`areaWhere` は確認の単位にする地名（`namedAreas` のレイヤー）の SQL の条件（既定は全部）、`clusterMeters` はどの地名にも入らない記録を 1 つの仮想の地域に寄せる距離（m、既定 3000）、`bufferMeters` は仮想の地域の範囲を広げる幅（m、既定 500）、`skipKinds` は確認しない大分類（完了で確認済み）。だれの記録を確認に回すかはチームの表の `DOUBLE_CHECK`（[チームの二重確認](../features/observations.md#だれの記録を確認に回すかチームの二重確認)。前の `skipRecorders` は使わなくなった。書いてあると設定の注意に出る）。`assignments`（分担）といっしょに指定（記録は担当の完了で確認待ちになる。ないと設定の注意に出る）。なければ確認の流れは使わない。[確認の流れ](../features/observations.md#確認の流れ)） | なし | [観測記録](../features/observations.md#観測記録)、[活動](../features/observations.md#活動大分類ごとの切り替え) |
| `localObservations` | `true`・`false` | `false` でローカルの GeoPackage を保存先にしない（`observationStores` だけ） | `true` | [観測記録](../features/observations.md#観測記録) |
| `offlineWork` | `true`・`false`・オブジェクト | サーバー障害時のオフライン作業。`enabled`（既定 `true`）、`cacheMB`（控えの上限、既定 500）、`probeSeconds`（復旧を確かめる間隔、既定 30） | 有効 | [オフライン作業](operations.md#サーバー障害時のオフライン作業offlinework) |
| `preload` | `true`・`false`・配列 | 起動直後に裏で読む Esri の表。配列は `satellites`・`requests`・`events` から | `true`（すべて） | [先読み](operations.md#先読み起動直後に-esri-の表を読む) |
| `observationVocabulary` | オブジェクト | `taxonomy`（分類の木。`{ "name", "levels", "parentNameLevels", "nameLabel", "members", "specs", "photos", "activities", "fields", "children" }`、名前だけの文字列も可。`parentNameLevels` は `levels` のうち[上の分類名も表示](../features/observations.md#上の分類名も表示)する階層。`members` は個体の名前か `{ "name", "specs", "photos", "note", "fields" }`（`specs` の `別名` が個体の別名）。`fields` はその分類以下（個体ならその個体だけ）の諸元の項目）、`kinds`（`taxonomy` がないときの種別）、`activities`（既定の活動）、`confidences`（確度。文字列か `{ "label", "color", "note", "en", … }`。`en` は英語の名前で通報の `confidence.en`、ほかのキー（`code` など）は通報の `confidence.code` など）、`defaultConfidence`（新規の記録の確度の初期値。すべての画像で同じなら `"推定"`、センサーの種別ごとなら `{ "光学": "確定", "SAR": "推定", "*": "不明" }`。種別は `satelliteKinds` の名前、`*` はほかの種別と種別の分からない画像。書かなければ「確度なし」。[確度の初期値](../features/observations.md#確度の初期値defaultconfidence)）、`specFields`（全体の諸元の項目。名前か `{ "name", "type": "text"・"number"・"list"・"url", "unit", "use" }`。`use` は使う所で `"both"`（分類と個体、既定）・`"class"`（分類だけ）・`"member"`（個体だけ）。既定の項目に個体だけの 番号・拠点・状態。所属は組織台帳の紐付けで、前に書いた「所属」はそのまま出る。大分類ごと・分類ごとの項目は `taxonomy` の分類の `fields`、個体だけの項目は `members` の `{ "name", "fields" }` に同じ形で書き、下の分類・個体に引き継ぐ。同じ名前を下で書くとそこから種類・単位を上書き、`{ "name", "off": true }` で上の項目をそこ以下で使わない。既定では 排水量 が 船舶 の項目）、`matchRadius`（同一候補の半径 m）、`lengthTolerance`（長さからの候補の許容 %。新しい記録で測った長さと分類体系の全長の差がこの割合までのものを出す。既定 10）、`unseenReasons`（不可の理由の候補。既定は 雲・霞・影・画像の欠け・その他） | 既定の分類体系（大分類ごとの活動つき） | [活動](../features/observations.md#活動大分類ごとの切り替え)、[分類体系の編集](../features/observations.md#分類体系の編集) |
| `observationMap` | オブジェクト | `labelSize`（観測記録ドックを開いている間の地図のラベル（対象物の名前・活動・不可範囲の名前）の大きさ。ポイント、6〜36） | `labelSize` 12 | [地図の表示](../features/observations.md#地図の表示observationmap) |
| `glossary` | URL かオブジェクト | 備考の単語集の Esri のテーブル（1 語 1 行、読むだけ）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_GLOSSARY`](esri-tables.md#tbl_glossary備考の単語集)） | なし（備考に候補を出さない） | [備考の単語集](../features/observations.md#備考の単語集glossary) |
| `textAssist` | オブジェクト | 文章の手伝いの小さな生成 AI。`{ "models": { 名前: 置き場所か { "path", "threads", "gpu" } か社内サーバー { "url", "model", "timeoutSeconds" } }, "tasks": { タスク: モデルの名前か { "model", "maxTokens", "prompt", "examples" } }, "keepMinutes" }`。タスクは `tidyNote`・`handoverDraft`・`noteFields`・`searchWords`・`summary`・`translate`・`requestDraft`（撮像依頼のフォームの依頼文から下書き）・`chat`（「ミカゲと話す」。表への質問と操作を一つのチャットで。9B 級以上。`tables`・`rules`・`examples`（`[{ "question", "sql" }]`）・`words`（操作を指す言葉を足す）。[ミカゲと話す](../features/analysis.md#ミカゲと話すchat)）・`dashboardPart`（部品の提案。統合データ分析のダッシュボードの「どう見せたい？」。3〜4B 級。[どう見せたい？](../features/analysis.md#どう見せたいdashboardpart)）・`ticketDraft`（チケットの下書き。統合データ分析の「新規チケット」の「文章から仮入力」で、種類を選び題名を書く。3B 級。割り当てなくても、言葉の手がかりだけで仮入力はできる。[文章から仮入力](../features/tickets.md#文章から仮入力)）。使う人が「担当と個人設定…」で「生成 AI の機能」を入れるまで出ない（オプトイン）。置き場所は ONNX Runtime GenAI のフォルダ・その `.zip`・`.zip` の URL。`gpu` は同じモデルを GPU 用（builder の `-e dml`）に変換したものの置き場所（書き方は `path` と同じ）で、先にそれを読み、読めないか GPU で書けなければ `path` で動く（[GPU で動かす](../../models/README.md#gpu-で動かすdirectml2026-11-29)）。社内サーバーは OpenAI 互換の `…/v1`（`model` はサーバーでの名前。QGIS の認証設定・プロキシを使う。`timeoutSeconds` は 5〜3600、既定 300） | なし（ボタンを出さない） | [文章の手伝い](../features/observations.md#文章の手伝い小さな生成-aitextassist) |
| `alertReports` | オブジェクト | 注目の記録の通報。`rules`（条件テーブル）・`geofences`（ポリゴンレイヤー）・`namedAreas`（地名のポリゴンレイヤー、項目 `place`）・`countries`（国のポリゴンレイヤー、項目 `country`）・`table`（通報テーブル、編集可）はそれぞれ URL か `{ "url", "fields", "where" }`。`minConfidence`・`presentOnly`（既定 `true`）、`notifyOnSave`（保存時のお知らせ、既定 `true`）、`live`（通知ドックの「通報」タブの自動更新: `{ "seconds": 30, "days": 7 }`（既定）・秒数・`false`）、`mail`（「通報」タブの「メールを作成」: `to`・`cc`・`bcc`・`subject`・`header`・`footer`・`encoding`・`maxLength`、`true` で宛先なし）、`score`（重要度スコア: `weights`・`rarity`・`minScore`、`false` で付けない）、`formats`（必須。名前付きのフォーマットの配列: `name`・`fields`・`delimiter`・`escape`・`header`・`footer`・`dateFormat`・`timeZone`・`newline`・`clipboard`・`file`・`columns`）、`default`（最初に選ぶフォーマットの名前）。建物台帳（`buildings.changes`）があれば、ジオフェンスに当たる建物の状態の変化も通報する | なし（メニューはあるが使用不可） | [通報](../features/observations.md#通報注目の記録alertreports) |
| `observationExports` | オブジェクト | 観測記録の書き出しのフォーマット。`formats`（名前付きの配列: `name`・`format`（`csv`・`json`）・`columns`・`schema`・`fileName`・`encoding`・`header`・`delimiter`・`newline`・`timeZone`・`dateFormat`・`digits`）、`default`、`namedAreas`・`geofences`（URL か `{ "url", "fields", "where" }`。なければ `alertReports` のもの） | 組み込みの「標準（CSV）」「標準（JSON）」のみ | [観測記録の書き出し](../features/observations.md#観測記録の書き出しobservationexports) |
| `assignments` | URL かオブジェクト | 分担（画像ごとの担当）の Esri のテーブル（編集可）。`{ "url", "fields", "where", "claimOnRecord", "mode", "staleHours", "checks" }`（`claimOnRecord: false` で記録を作る・変えるときに担当を取らない。`mode`: `"shared"` 協業 = 同じ画像を何人でも（既定）、`"exclusive"` 排他 = 1 画像 1 人。`staleHours`: 「動きなし」と出すまでの時間（既定 12）。`checks`: 点検の `{ "nearMeters", "off", "placeMeters", "speedMargin", "speedFields" }`） | なし（分担は出ない） | [分担と引き継ぎメモ](../features/observations.md#分担と引き継ぎメモassignmentshandover) |
| `imageReviews` | URL かオブジェクト | 画像の評価（画像 × 地名ごとに、判読に使用できるか・雲量・理由）の Esri のポリゴンのレイヤー（編集可）。`{ "url", "fields", "where", "areas" }`。地名は `namedAreas` から読み、`areas`（`{ "kinds", "uses", "categories" }`）で評価に出す地域の種類・用途・カテゴリーを決める（2026-12-24。なければ画像に写っている地域すべて） | なし（評価は出ない） | [画像の評価](../features/observations.md#画像の評価imagereviews) |
| `imageDone` | URL かオブジェクト | 新着画像の「判読済み」（自分が判読を終えた画像、1 人 1 画像 1 行）の Esri のテーブル（編集可。書くのは MIKAGE）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_IMAGE_DONE`](esri-tables.md#tbl_image_done判読済み)） | なし（「判読済み」のボタンを出さない） | [新着画像](../features/images.md#新着画像ブラウザ) |
| `handover` | オブジェクト | 引き継ぎメモ。`table`（保存先、編集可）・`hours`・`dueHours`・`limit`・`dateFormat`・`timeZone`・`newline`・`file` | 保存先なしで作成・コピーのみ | [分担と引き継ぎメモ](../features/observations.md#分担と引き継ぎメモassignmentshandover) |
| `events` | オブジェクト | イベント（地震対応など）。`layer`（イベントのポリゴンレイヤーかテーブル、編集可）・`links`（紐付けテーブル、編集可）はそれぞれ URL か `{ "url", "fields", "where" }`。`kinds`（種別の候補、文字列の配列）| なし（ドックはあるが使用不可） | [イベント](../features/observations.md#イベント地震対応などevents) |
| `referenceInfo` | URL かオブジェクト | 出典つきの参考情報。`layer`（参考情報のポイントレイヤー、編集可）・`links`（イベント・対象物・記録との紐付けテーブル、編集可。なければ紐付けなし）はそれぞれ URL か `{ "url", "fields", "where" }`。`days`（観測記録で画像の前後に数える日数、既定 7）。URL だけならレイヤー | なし（ドックはあるが使用不可） | [出典つきの参考情報](../features/observations.md#出典つきの参考情報referenceinfo) |
| `roleGroups` | オブジェクト | 担当ごとのポータルのグループ（そこに入っている人がその担当。「担当と個人設定…」でチェックすると参加、外すと抜ける）。`{ "portal": ポータルの URL, "groups": { "PLANNER": グループの ID, … } }`。キーは `PLANNER`・`REQUESTER`・`OBSERVER`・`INTERPRETER`・`TRAINER`・`INSTRUCTOR`・`ADMIN`（書かない担当はこの PC にだけ保存）。`portal` は [`signIn`](#サインインsignin) の `iwa`・`saml` にあるもの（省くと最初のもの）。グループは [`create_role_groups.py`](../arcgis-setup.md#担当のグループを作るcreate_role_groupspy) で作る | なし（担当はこの PC にだけ保存） | [担当と使える機能](../features/screen.md#担当と使える機能rolegroups) |
| `users` | URL かオブジェクト | 一人ひとりの行（主たるチーム・記録者名）を利用者名ごとに置く Esri のテーブル（編集可、1 人 1 行）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_USERS`](esri-tables.md#tbl_users利用者)） | なし（主たるチームと記録者名はこの PC にだけ保存） | [利用者の表](../features/screen.md#利用者の表users) |
| `training` | `true`・`false`・オブジェクト | 練習モード。`false`（か `{ "enabled": false }`）で出さない。`{ "services": { "本番のサービスの URL": "練習用のサービスの URL" } }` で、練習を始めるたびにこの設定ファイルの URL を練習用のサービスに置き換えて練習用の設定を組み立てる（サービスかレイヤー、長く一致するほうが優先。置き換えなかったサービスは読むだけで、練習中は書き込まない［E706］。担当・利用者・監査ログ・機能の使われ方は入れない）。`{ "config": "練習用の設定ファイル" }` で、内蔵の見本の代わりに組織の練習用サービスを指す設定ファイルで練習する（パスか URL、相対パスはこの設定ファイルのフォルダから。`services` とはどちらか一方）。`imageCatalogs` の `mode` が `training`・`both` のカタログは、練習データのカタログの後ろに出す（読むだけ）。内蔵の見本では、衛星・分類体系・地名・イベントの種類・備考の単語集をこの設定ファイルから読む（`fromProduction`: `false` で見本だけ、名前の配列でその台帳だけ）。`scoring` で判読の練習の採点のしかた（位置の許容・項目の割合・種別の部分点・誤りの減点・測るの許容・合格点）。`exercises` で判読の練習の組織の問題・正解・結果の表（`{"exercises": URL, "answers": URL, "results": URL}`、[`TBL_TRAINING_EXERCISE` など](esri-tables.md#tbl_training_exercise判読の練習の問題)） | `true`（内蔵の見本: 東京湾・横須賀。台帳はこの設定ファイルのもの） | [練習モード](../features/screen.md#練習モードtraining) |
| `interests` | オブジェクト | 個人の関心地域・地点。`points`（ポイントのレイヤー、編集可）・`areas`（ポリゴンのレイヤー、編集可）はそれぞれ URL か `{ "url", "fields", "where" }`（どちらか 1 つでも可）。`label`（カードの見出し、既定「関心地域・地点」）、`color`（新しく作るときの色、既定 `#f97316`）。`footprintLayers` とは別に 1 回だけ書き、すべてのカタログのカードに出る | なし（ドックはあるが使用不可） | [個人の関心地域・地点](../features/images.md#個人の関心地域地点interests) |
| `namedAreas` | URL かオブジェクト | 共有の関心地域（2026-11-24）。地名のレイヤー（`TBL_NAMED_AREA`、編集可）の URL か `{ "url", "fields", "where", "categories", "countries", "idPrefix", "idDigits", "label", "kinds", "lists", "listItems" }`。`categories` はカテゴリーの表（`TBL_AREA_CATEGORY`、編集可）、`countries` は国のレイヤー（なければ `alertReports.countries`）、`idPrefix`・`idDigits` は空の管理番号に付ける番号の形（既定 `NA-`・6 桁）、`label` はカードの見出し（既定「共有の関心地域」）、`kinds` は種類（`KIND`）の選択肢の配列（書いた順。文字列か `{ "name", "en" }`。保存で `KIND_EN` に `en`、なければ空。書かなければ種類の欄を出さない）、`lists`・`listItems` は管理番号リストの表（`TBL_NAMED_AREA_LIST`・`TBL_NAMED_AREA_LIST_ITEM`、編集可。両方書く。画像カタログの範囲「管理番号リスト」、2026-12-04）。用途（`AREA_USE`）が関心地域・両方の行を新着画像のカードと「関心地域・地点」の「共有」に出し、全員が編集できる | `alertReports.namedAreas`（あれば。なければ「共有」は使用不可） | [共有の関心地域](../features/images.md#共有の関心地域namedareas) |

#### 地図・レイヤー・場所

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `baseMaps` | 配列 | `id`・`label`・`url`・`type`（`xyz`・`mvt`・`style`・`esri`。省略時は URL から判断）・`style`・`maxZoom`・`attributions`。書くと一覧をこれで置き換え | 地理院・OSM | [背景地図](../features/map.md#背景地図) |
| `defaultBaseMap` | 文字列 | 起動時の背景地図の `id` | なし | [背景地図](../features/map.md#背景地図) |
| `layers` | 配列 | 空のプロジェクトで起動したときに追加。`type`（`cog`・`file`・`wms`・`wmts`・`wfs`・`esri`・`ogc-features`・`ogc-tiles`・`wcs`・`ogc-coverage`・`xyz`）、`url`、`layer`（サービスのとき必須。`esri` はレイヤー番号か、サービスでのレイヤー名。URL が `…/FeatureServer/0`・`…/MapServer`・`…/ImageServer` なら省略可）、`matrixSet`・`format`・`bbox`・`filter`（`settings` はビューアだけの表示ルールで、プラグインは使わない）、`visible`（`false` で最初は非表示。既定 `true`）、`pinned`（`true` で一番上に固定。既定 `false`） | なし | [起動時のレイヤー](../features/map.md#起動時のレイヤー) |
| `geocoders` | 配列 | `type`（`gsi`・`nominatim`・`arcgis`・`features`・`csv`）、`url`、`label`、`field`（`features` のとき必須。`features` は属性名の配列で複数可、先頭が地名） | なし（地名は検索しない） | [座標・地名へ移動](../features/map.md#座標地名へ移動) |
| `shapeReceiver` | `true`・`false`・オブジェクト | AutoMap・リンク・この PC のプログラムから図形を受け取って地図に表示（`127.0.0.1` だけで待ち受け）。`enabled`、`port`（既定 `47631`）、`origins`（受け取る送信元。既定 `["chrome-extension://*"]`） | 有効 | [外部から図形を受け取る](../features/map.md#外部から図形を受け取るautomap-などshapereceiver) |
| `layerTemplates` | 配列 | `name`（必須）・`geometryType`・`fields`（`[{ "name", "type", "alias", "required", "length", "min", "max", "defaultValue", "codes" }]`）・`title`・`description` | 組み込みのテンプレートだけ | [新規スクラッチレイヤー](../features/map.md#新規スクラッチレイヤーテンプレート) |
| `arcgisPortals` | 配列 | `url`（ポータルの https）・`clientId`（必須）・`label` | なし | [ArcGIS Web マップ](../features/map.md#arcgis-web-マップ) |
| `movingFeeds` | 配列 | `type`（`websocket`・`sse`・`poll`）、`url`、`label`、`interval`（秒）、`fields`（`id`・`time`・`lat`・`lon` など）、`kind`（`ship`・`aircraft`） | なし | [移動体](../features/observations.md#移動体aisads-b) |
| `gpServices` | 配列 | `url`（GP サービスか OGC API – Processes）・`label` | なし | [サーバー処理](../features/analysis.md#サーバー処理) |
| `sarSimService` | オブジェクトか文字列 | `url`（SAR シミュレーションの Web ツール …/GPServer）・`jobs`（同時に送る区画、1〜16、既定 4）。文字列なら URL だけ | なし（PC で計算） | [SAR シミュレーション](../features/enhance.md#sar-シミュレーションsarsimservice) |
| `spatialEtl` | オブジェクト | 統合データ分析の「空間 ETL」。`python`（ArcGIS Pro の python.exe、必須）・`connections`（名前 → SDE の .sde）・`folders`（名前 → 共有フォルダ）・`portal`（Web ツールを公開するポータル。なければ `signIn` のポータルが 1 つならそれ）・`tryLimit`（試し実行で読む行、1〜5000、既定 500）・`timeoutMinutes`（既定 30）。接続とフォルダはサーバーのデータストアに登録したものと同じパス | なし（空間 ETL を使わない） | [空間 ETL](../features/analysis.md#空間-etlspatialetl)・[公開の準備](../arcgis-setup.md#空間-etl-の-web-ツールを公開する準備arcgis-enterprise) |

#### AI

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `aiModels` | 配列 | 検出: `url`（必須）・`task`（`detect`・`obb`・`segment`）・`inputSize`・`classes`（配列か `"coco"`）・`format`・`channels`（`rgb`・`bgr`）・`mean`・`std`・`maxDetections`・`strides`・`score`・`iou`（確信度と重なりのしきい値、0 と 1 の間）・`kinds`（クラス → 種別、プラグインだけ）。SAM: `encoder`・`decoder`・`inputSize` | なし | [AI](../features/ai.md#ai物体検出クリック抽出) |
| `detectionOutputs` | 配列 | 検出結果の転記先。`url`、`fields`（`imageId`・`class`・`score`・`status` など）、`statusValues`、`constants`、`aiResults`（`false` で観測記録ドックの AI の結果に読まない。既定 `true`） | なし | [AI](../features/ai.md#ai物体検出クリック抽出)・[AI 結果](../features/ai.md#ai-結果外部aiプラグイン内の物体検出) |
| `aiResultSources` | 配列 | 外部 AI の結果。`url`、`fields`（`imageId`・`id`・`class`・`score`・`model`・`jobId`（書くと、同じ画像・同じモデルの結果は[最新の実行の分だけ](../features/ai.md#最新の実行だけを出すfieldsjobid)）・`detectedAt`・`name`・`kind`・`activity`・`length`・`heading`・`width`・`note`）、`kinds`、`minScore`（0〜1）、`continuation`（この出どころだけの継続の判定。形は `aiContinuation` と同じで、書いたキーだけ優先）、`maxResults`、`activity`・`confidence`（取り込み時の既定）、`where` | なし | [AI 結果](../features/ai.md#ai-結果外部aiプラグイン内の物体検出) |
| `aiContinuation` | オブジェクトか `false` | AI 結果を取り込むときの継続の判定。`rules`（自動継続のルールの配列。ルールの中の条件はすべて満たし、どれか 1 つのルールで自動継続: `label`・`near`（m）・`centerInRecord`・`recordInAi`・`overlap`（0〜1）・`kind`（`same`・`related`・`sibling`・`any`）・`lengthGap`（0〜1）・`headingGap`（°）・`minScore`（0〜1））、`candidateRadius`（m）、`unique`、`checkScore`（0 より大きく 1 以下。点検で継続にする確信度: 自動継続に当てはまり確信度がこれ以上のものは、「点検して完了」の窓の一覧で確かめて継続にできる。出どころの `continuation` では `false` で「その出どころは点検で継続にしない」）。外部 AI・転記先・プラグイン内の検出すべてに効く。`false` で照合しない | 50 m 以内（か長さの半分）・分類が同じか上下・長さの差 30% 以内、候補は 300 m。`checkScore` はなし（点検では継続にしない） | [継続の判定](../features/ai.md#継続の判定aicontinuation) |

#### 編集の記録

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `editTracking` | オブジェクトか `false` | 書き込む Esri のレイヤー・テーブルの作成日時・作成者・更新日時・更新者。`userVariable`（ユーザー名の環境変数、既定 `USERNAME`）、`user`（固定のユーザー名）、`fields`（`createdAt`・`createdBy`・`updatedAt`・`updatedBy`。既定 `CREATED_DATE`・`CREATED_USER`・`UPDATED_DATE`・`UPDATED_USER`）、`enabled`。`false` で書かない | 既定の属性名があるレイヤーに書く | [作成者・更新者の記録](operations.md#作成者更新者の記録edittracking) |
| `auditLog` | オブジェクト・文字列（送り先）か `false` | 操作の監査ログと自動送信。`folder`（送り先、`{user}`・`{computer}`・`{yyyy}`・`{mm}`・`{dd}`）、`sendMinutes`（既定 10）、`format`（`jsonl`・`csv`）、`encoding`、`events`（`session`・`config`・`edit`・`offline`・`open`・`export`・`copy`・`error`）、`values`、`keepDays`（既定 90）、`localFolder`、`enabled`。`false` で記録しない | この PC にだけ記録（送らない） | [監査ログ](operations.md#監査ログauditlog) |
| `featureUse` | 文字列（URL）・オブジェクトか `false` | 機能の使われ方の回数と迷った時間（使うまでの時間・使わずに閉じた回数・ヘルプ・エラーコード）を足していくテーブル（`TBL_FEATURE_USE`）。`url`・`fields`（`date`・`user`・`roles`・`dock`・`feature`・`place`・`count`・`minutes`・`version`・`send`）・`where`（集計で読む行）・`sendMinutes`（既定 60、5 以上）・`enabled`。`false` で数えない | この PC の中だけで数える（送らない） | [機能の使われ方](operations.md#機能の使われ方featureuse) |

#### 機密区分

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `classification` | オブジェクトか `false` | 機密区分の表示。`levels`（区分を低い順に: `name` 必須・`code` 列に入れる[符号](operations.md#区分の符号と日本語英語の名前)・`en` 英語の名前・`mark` 印・`color`・`note` 取扱い）、`categories`（[情報の種類](operations.md#レベルと情報の種類): `name` 必須・`code`・`en`・`mark`）、`default`（書いていない表の区分。名前か符号、種類も付けるなら `{ "level", "categories" }`）、`tables`（表の名前 `TBL_…` → `default` と同じ形。ビュー `VW_…` も。なければ、もとの表の区分を重ねたもの）、`qgisBar`（`true` で QGIS の地図の上端の帯とステータスバーの印を出す。既定 `false`）。画像・記録・参考情報・衛星は、列 `SECURITY_LEVEL`・`SECURITY_CATEGORY` で[1 件ごと](operations.md#1-件ごとの機密区分)にも付く | 何も出さない | [機密区分の表示](operations.md#機密区分の表示classification) |

#### 日時

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `timeZones` | 配列 | `match`（URL の正規表現、必須）・`timeZone`（必須）・`serviceTimeZone`・`label` | なし | [日時のタイムゾーン](operations.md#日時のタイムゾーンtimezonetimezones) |
| `timeZone`・`serviceTimeZone`（各項目の中） | 文字列 | `layers`・`imageCatalogs`・`observationStores`・`detectionOutputs`・`aiResultSources`・`satelliteCatalogs`・`sensorCatalogs`・`movingFeeds`・`gpServices` の要素に書ける。IANA 名（`Asia/Tokyo`）・時差（`+09:00`）・Windows の名前。`timeZones` より優先 | サービスの申告、なければ UTC | [日時のタイムゾーン](operations.md#日時のタイムゾーンtimezonetimezones) |

#### 一覧

| 項目 | 形 | 主な中身 | 既定 | 詳しく |
| --- | --- | --- | --- | --- |
| `columnDrag` | `true`・`false` | `false` で一覧の列を見出しのドラッグで並べ替えない（見出しの右クリックのメニューだけ） | `true` | [一覧のビュー](../features/screen.md#一覧のビュー列並べ替え絞り込みの保存) |
| `browser` | 文字列 | MIKAGE がウェブページ（統合データ分析・ダッシュボード・新着画像、ヘルプの「ブラウザで開く」、参考情報・分類体系のリンク）を開くブラウザ。`"chrome"`: Google Chrome を MIKAGE が探して起動する（Windows の既定のブラウザが Edge のままでも。ない PC は既定のブラウザ）。`"default"`: Windows の既定のブラウザ。ブラウザの実行ファイルのパスも可（`%ProgramFiles%` などの環境変数を書ける）。各自が「担当と個人設定…」の「ブラウザ」で変えられる | `"default"` | [ブラウザ](../features/screen.md#ブラウザbrowser) |
| `analysisCacheMinutes` | 数 | データ分析で、同じ表への同じ問い合わせにメモリの答えを使う分数（0〜1440、0 で使わない） | 5 | [データ分析](../features/analysis.md#データ分析) |
| `dashboards` | URL かオブジェクト | 統合データ分析のダッシュボードを置く Esri のテーブル（編集可、1 ダッシュボード 1 行。書くのは MIKAGE）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_DASHBOARD`](esri-tables.md#tbl_dashboardダッシュボード)）。書くと MIKAGE を起動したときに統合データ分析のサーバーを立てる（共有のリンクがすぐ開く） | なし（ダッシュボードの画面に理由） | [ダッシュボード](../features/analysis.md#ダッシュボード) |
| `dashboardComments` | URL かオブジェクト | ダッシュボードのコメントを置く Esri のテーブル（編集可、1 コメント 1 行。書くのは MIKAGE）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_DASHBOARD_COMMENT`](esri-tables.md#tbl_dashboard_commentダッシュボードのコメント)） | なし（「コメント」のボタンが出ない） | [ダッシュボード](../features/analysis.md#ダッシュボード) |
| `dashboardRevisions` | URL かオブジェクト | ダッシュボードを保存するたびの版（新しい 25 版まで）を置く Esri のテーブル（編集可、1 版 1 行。書くのは MIKAGE）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_DASHBOARD_REVISION`](esri-tables.md#tbl_dashboard_revisionダッシュボードの変更履歴)） | なし（「履歴」のボタンが出ない） | [ダッシュボード](../features/analysis.md#ダッシュボード) |
| `dashboardMetrics` | URL かオブジェクト | ダッシュボードの共通の指標（「撮像率」などの式と元のデータの定義）を置く Esri のテーブル（編集可、保存ごとに 1 行。書くのは MIKAGE で、担当「管理者」の人だけ）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_DASHBOARD_METRIC`](esri-tables.md#tbl_dashboard_metricダッシュボードの共通の指標)） | なし（「共通の指標」のボタンが出ない） | [ダッシュボード](../features/analysis.md#ダッシュボード) |
| `dashboardEditing` | URL かオブジェクト | ダッシュボードを今編集している人を置く Esri のテーブル（編集可、編集中の画面 1 つに 1 行。書くのは MIKAGE）。`{ "url", "fields", "where" }`（既定の属性名は [`TBL_DASHBOARD_EDITING`](esri-tables.md#tbl_dashboard_editingダッシュボードの編集中の人)） | なし（「…も編集中」が出ない。同時の編集を合わせることはできる） | [ダッシュボード](../features/analysis.md#ダッシュボード) |
| `tickets` | オブジェクト | [チケット管理](../features/tickets.md)の 10 個の Esri の表（すべて編集可、書くのは MIKAGE）。`url`（チケット [`TBL_TICKET`](esri-tables.md#tbl_ticketチケット)）・`projects`・`options`・`comments`・`changes`・`links`・`watches`・`works`・`plans`・`settings`（どれも必須。URL か `{ "url", "fields", "where" }`）と、`feedbackProject`（「不具合・要望の連絡」ドックの送り先のプロジェクトの ID、`"TP-…"`。統合データ分析の「チケット」のプロジェクトの設定からコピー） | なし（タブ「チケット」も「不具合・要望の連絡」ドックも出ない）。`feedbackProject` だけがないときは、タブは出てドックは出ない |
| `notices` | URL かオブジェクト | [汎用通知](../features/tickets.md#汎用通知notices)の Esri のテーブル（編集可、書くのは MIKAGE。[`TBL_NOTICE`](esri-tables.md#tbl_notice通知)）。`{ "url", "fields", "where", "mail" }`。`mail` は[通知のメール](../features/tickets.md#通知のメールnoticesmail)（`server`・`port`・`startTls`・`from`・`address`・`groupAddress`・`titleLevel`・`kinds`。なければ送らない） | なし（起票の通知はプロジェクトの管理者だけに届く。ほかの通知はそのまま） |
| `knowledge` | オブジェクト | [ナレッジ](../features/knowledge.md)の 4 個の Esri の表（すべて編集可、書くのは MIKAGE）。`url`（記事 [`TBL_KNOWLEDGE`](esri-tables.md#tbl_knowledgeナレッジの記事)）・`links`・`figures`（添付を有効に）・`revisions`（どれも必須。URL か `{ "url", "fields", "where" }`） | なし（タブ「ナレッジ」も、記録フォームの「見分け方」も出ない） | [ナレッジ](../features/knowledge.md) |
| `dataChanges` | オブジェクト | [データ管理](../features/data-management.md)の 2 個の Esri の表（どちらも編集可、書くのは MIKAGE）。`url`（データの変更の記録 [`TBL_DATA_CHANGE`](esri-tables.md#tbl_data_changeデータの変更の記録)）・`items`（どちらも必須。URL か `{ "url", "fields", "where" }`）。分類体系を表（`observationStores[].taxonomyTable`）に持つときに使う | なし（「データ管理」は出ない。分類の前の名前の読み替えもしない） | [データ管理](../features/data-management.md) |
| `uptime` | 文字列かオブジェクト | [稼働の確認](../features/uptime.md): ArcGIS・画像のフォルダ・定期処理などが動いているかを、1 台の PC の外部ツール（`scheduled_watch.py`）が 5 分おきに確かめてメールする（`tickets.feedbackProject` があれば、停止のチケットも作る）。結果を置く共有フォルダのパスか `{ "folder", "summaryAt", "mailTo", "slowSeconds", "certificateDays", "freePercent", "imageHours", "imageFolders", "jobMinutes", "tleDays", "cloudHours", "keepDays" }`（[中身](../features/uptime.md#設定ファイルuptime)） | なし（確かめない。定期処理の最後の実行も残さない） |
| `analysisTables` | 配列 | 統合データ分析（ブラウザ）の SQL とダッシュボードで、MIKAGE の表のほかに読む表（読むだけ）。データベースのビューを公開したサービスの URL（`…/FeatureServer`・`…/MapServer`）なら中のレイヤーと表をすべて、レイヤーの URL（`…/FeatureServer/3`）ならそれだけ。`{ "url", "name", "label", "where" }` も可（`name` は SQL での名前、レイヤーの URL のときだけ）。SQL での名前は既定でサービスでのレイヤーの名前（所有者 `MIKAGE.` は外す） | なし | [そのほかの表（ビューなど）](../features/analysis.md#そのほかの表ビューなど) |
| `analysisDirect` | 真偽 | 統合データ分析（ブラウザ）のページが表をサーバーへ直接読むか。MIKAGE は統合 Windows 認証のポータルからページ用のトークン（ページのオリジン `http://127.0.0.1:<analysisPort>/` に結び付け、1 時間）を渡すだけで、読み込みは QGIS を通らない。`timeZone` のある表も直接（日時の直しはページがする）。SAML・「設定…」の認証設定・オフライン作業中のサーバーと、ページから届かないサーバー（CORS の許可なし）は MIKAGE を通す。ポータル・ArcGIS Server で許可するオリジンを絞っているときは `http://127.0.0.1:47632` を足す（[統合データ分析（ブラウザ）](../features/analysis.md#統合データ分析ブラウザ)）。false ですべて MIKAGE を通す | true | [統合データ分析（ブラウザ）](../features/analysis.md#統合データ分析ブラウザ) |
| `analysisPort` | 数 | 統合データ分析（ブラウザ）のサーバーのポート（1024〜65535）。ページのアドレス `http://127.0.0.1:<番号>/` とダッシュボードの共有のリンク `http://127.0.0.1:<番号>/dashboard/<ID>` に入るので、全員の設定ファイルで同じ番号に。使われていれば（2 つ目の QGIS・ほかのソフト）空いている番号で立て、空いたらこの番号でも立てる。変えたら QGIS を再起動 | 47632 | [ダッシュボード](../features/analysis.md#ダッシュボード) |

### 設定ファイルに書かないもの

- 設定ファイルのパス・URL、記録者、サービスごとの認証設定、`pathMappings` で選んだフォルダなどは各自の QGIS に保存する（下の[設定](install.md#設定)の表）
- 公開した版の番号・日時・変更のメモは、設定ファイルではなく[アイテム](#設定ファイルの配布configitem)に入る
- ZIP に同梱・固定するかどうかは設定ファイルの項目ではなく、ZIP を作るときの `--config`・`--lock-config`（[導入](install.md#導入)）
- 増えたり変わったりする対応表などのデータは、設定ファイルではなく Esri のテーブル・レイヤーに置き、設定ファイルには属性名・テーブルの URL だけを書く（分類体系の `taxonomyTable` など）

ビューアとの違い（プラグインだけの項目、ビューアと読み方が違う項目）は [docs/differences.md](../differences.md)。
