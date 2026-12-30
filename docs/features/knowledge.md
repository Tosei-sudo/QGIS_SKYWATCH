# ナレッジ

見分け方・判読の要領・ルールを「記事」にして貯め、観測記録を書きながらその場で開く機能（2026-12-30、tsudo「AIモデルの管理以外スレッドわけて設計してみて」。設計方針 https://claude.ai/artifact/3uqVnMLjQaPtT29jhXB9pY を承認、段階 1・2）。統合データ分析のタブ「ナレッジ」で書いて読み、QGIS の記録フォームの「見分け方」から開く。設定ファイルに `knowledge`（表 4 つ）があるときだけ出る。

このページは、画面の決まりと、ページ・QGIS・MIKAGE の間の取り決め（窓口・型・本文の書き方）の正本。表は [`TBL_KNOWLEDGE` など](../admin/esri-tables.md#tbl_knowledgeナレッジの記事)、入れ方は[ナレッジの表を足す](../arcgis-setup.md#ナレッジの表を足す)。

## 決まり

| 種類 | コード | 書くこと | 公開 |
| --- | --- | --- | --- |
| 見分け方 | `IDENTIFY` | 似た分類の比較、センサーごとの写り方、実例 | すぐ |
| 判読の要領 | `METHOD` | 並んだ艦の分け方、SAR での向きの決め方など | すぐ |
| 分類のルール | `CLASS_RULE` | 分類を足す基準、名前の付け方など。分類体系の運用のルールブックはここに置く | 管理人の承認のあと |
| 運用のルール | `WORK_RULE` | 確度の付け方、引き継ぎの決まりなど | 管理人の承認のあと |

- **書くのはだれでも**。ルールの 2 つだけは、管理人が承認するまで公開しない。管理人が自分で保存したルールはすぐ公開する。ルールの記事を別の種類に変えるときも承認が要る
- **管理人**は記事ごとに 1 人（`MANAGER_USER`）。担当「管理者」の人（`knowledge.manage`）は、いつでも全部の記事の管理人。ルールの記事の管理人は、はじめに公開か承認をした人がなり、あとで変えられる
- **版**は公開のたびに 1 つ増えて残る。前の版との違いを見て、前の版の中身で保存し直せば戻る
- **同時の編集**: 保存は、書き始めたときの版（`base`）を添える。そのあとにほかの人の版が公開されていたら、書き込まずに `conflict` を返す。違いを見せて確かめ、`over: true` で送り直すと上書きする（前の版は残る）
- **下書き**は 1 人 1 記事に 1 つ。書いている間に MIKAGE が表へ保存し、本人だけに見える。ブラウザには残さない
- **差し戻し**には理由が要る。理由は、直して送り直すまで本人の下書きに出る
- **見直しの時期**: 間隔（月）を記事ごとに持つ。保存か「確かめた」から数え、過ぎると印が付く。「確かめた」はルールは管理人、ほかはだれでも
- **しまう**: 消す代わりに一覧とフォームから外す（リンクからは開く。戻せる）。見分け方・要領は最初に書いた人と管理人、ルールは管理人だけ
- **機密区分**は、本文に載せた写真の区分より下にならない（保存のときに上げて知らせる）。ほかの画面と同じく表示だけで、見る人は絞らない
- 記事は分類（`CLASS_ID`）と個体（`MEMBER_ID`）に **ID** でつなぐ。名前を直しても切れない。活動には ID がないので、活動の記事は大分類に付ける。分類が消えたあとは、書いた時の名前を出す（`gone`）
- 記事を引用するときは「題名（`KN-XXXXXXXX`）」。画面はこの ID を見つけてリンクにする

## 通知

QGIS の「通知」ドックのタブ「ナレッジ」（`mikage/ui/knowledge_feed.py`。確かめる間隔と一覧の形は「チケット」と共通の `ui/polled_feed.py`）。設定に `knowledge` があるときだけ出る。練習モードでは出さない。

| 出るもの | だれに | 消えるとき |
| --- | --- | --- |
| 承認待ち | 管理人（自分が書いたものを除く） | 承認・差し戻し・取り下げ |
| 差し戻し | 書いた人 | 送り直すか、下書きを消す |
| 承認されて公開 | 書いた人（自分で承認したものを除く） | 14 日たつ |
| 見直しの時期 | 管理人（いない記事は、今の版を書いた人） | 「確かめた」か保存 |

- 表には書かず、見るたびに記事の表から作る。用が済むと消える
- まだ見ていないものは太字。その数をタブとツールバーの「通知（n）」に足す。タブを見ると 0 になる（見た記録はこの QGIS の中だけ）
- ドックを出している間は 2 分ごと、閉じていても 15 分ごとに確かめる（`features/knowledge.py`）。新しいものはメッセージバーで 1 回だけ知らせる。ブラウザで承認や保存をすると、すぐに読み直す
- ダブルクリックか「開く」で、その記事をブラウザのタブ「ナレッジ」で開く（`#knowledge/KN-XXXXXXXX`）

## QGIS の画面

記事を開く窓は 1 つ（`ui/knowledge_window.py`）。開いた画面の横に出て、出したまま作業を続けられる。上に記事の一覧（近い順。右に、なぜ出ているか）、下に記事。「←」で前の記事に戻り、「ナレッジで開く」でブラウザのタブ「ナレッジ」に移る。写真のクリックで大きく見て、写した記録を QGIS で開ける。

| 画面 | すること |
| --- | --- |
| 記録フォームの「分類」 | 「見分け方 n」で窓を開く。n は選んだ分類（既知の個体の名前があれば個体も）の記事の数。0 件のときは押せない。候補の種別が 2 つ以上で、全部を比べる記事があれば、ボタンに色が付き、その記事が先頭 |
| 窓の「〜に決める」 | フォームの候補の種別（なければ、記事が比べている分類）の 1 つを、フォームの分類に入れる。候補の種別は消える |
| 記録（一覧の「その他 ▾」・右クリック、フォームの「その他 ▾」） | 「実例としてナレッジに追加…」。記録の画像を、今の表示（補正・並び）のまま切り抜き、説明と記事を選んで追加。画像を開いていなければ「画像を表示」で開く。ルールの記事は管理人だけ |
| 判読の練習 | 採点結果の解説の下に「見分け方: 題名」（正解と答えた種別を比べる記事、なければ正解の記事）。結果の履歴の「取り違えやすい組み合わせ」にも同じリンク。**試験の間は「見分け方」を使えない** |
| 記録の確認 | 「記事を引用」で、選んだ記録の「指摘」に「題名（`KN-…`）」を書く（記録を選んでいなければ理由の欄）。引用した記事は「記事:」の行のリンクになり、差し戻された人も同じ所から開く |
| 分類体系の編集 | 「分類のルール n」。選んだ分類と上の分類のルール、次に分類を決めていないルール。何も選ばなければ全部 |

- 窓は、記録中の対象物を隠さない所に出す（ドックの横、だめなら対象物の反対側、狭ければ幅を 380px まで縮める。`place_across`）。動かした窓はその場所のまま。「見分け方」を押したときに対象物に重なっていれば、よける
- 「見分け方」の行は、記事がなくても出しておく。下の選択肢の位置を動かさないため
- フォームで分類を変えると、開いている窓も続けて変わる。読んでいる記事が新しい一覧にもあれば、そのまま
- 記事の一覧（本文なし）は 1 回読んで持っておき（`qgis_io/knowledge_shelf.py`）、分類を選ぶたびにサーバーに聞かない。5 分たって画面が使うとき、この MIKAGE から記事を書いたときに読み直す。読めないとき（オフライン）は、前に読んだものを使う
- 本文と写真は、記事を開いたときに読む

| ファイル | すること |
| --- | --- |
| `features/knowledge.py` | 窓口 `ports.knowledge()`（`ui/ports.py` の `KnowledgePort`）を作り、通知とつなぐ |
| `ui/knowledge_screens.py` | 窓口の中身。窓と「実例に追加」を開く |
| `ui/knowledge_window.py`・`knowledge_article.py` | 記事の窓と、記事 1 つの表示 |
| `ui/obs_dock/knowledge.py` | 記録フォームの「見分け方」と、記録からの「実例に追加」 |
| `ui/knowledge_example.py`・`qgis_io/record_picture.py` | 「実例に追加」の画面と、画像の切り抜き |
| `ui/knowledge_cite.py`・`knowledge_rules.py` | 記事の引用と、分類のルール |
| `qgis_io/knowledge_shelf.py` | 手元の一覧 |

## 統合データ分析のタブ

探す・読む・書く・承認する・手入れ（見直しの時期、記事のない分類、しまう、管理人の変更）は、タブ「ナレッジ」。ダッシュボードの「観測記録の作成」にも「見分け方 n」があり、フォームの横の窓で読む。画面の決まりは mikage-analysis の README「ナレッジ」にあり、ここには MIKAGE との取り決めだけを書く。

- 承認待ちの記事を `#knowledge/KN-XXXXXXXX` で開くと、管理人にはその場で承認と差し戻しが出る。通知の「開く」はこのアドレスを使う
- 書かなかったひな形の所（空の項目・中身のない見出し）は、公開するときに除く。下書きには残す

## どの記事を出すか

`find.fitting`（窓口は `for`）。分類の表を上へたどり、次の順に並べる。しまった記事は出さない。

1. `BOTH`: 候補の種別が 2 つ以上あるとき、その全部に別々の分類でつながる記事（比べる記事）
2. `MEMBER`: その個体の記事
3. `CLASS`: その分類の記事
4. `ABOVE`: 上の分類の記事（近い順）

同じ順の中は、見分け方 → 要領 → 分類のルール → 運用のルール、新しい順。

記事のない分類（`uncovered`）は、直近 365 日の記録が多い分類から、見分け方が 1 つもつながっていないものを並べる。上の分類に見分け方があるものは `above: true`。下に分類のある大分類は出さない。

## 本文の書き方

Markdown の一部だけを使う。ページと QGIS は同じ決まりで読む（`mikage/core/knowledge/markdown.py` と mikage-analysis の `src/knowledge/markdown.ts`。両方を `mikage/tests/knowledge_markdown.json` の例で確かめる）。

| 書くもの | 書き方 |
| --- | --- |
| 見出し | `## 見る所`・`### 小さい見出し`（`#` も `##` と同じ） |
| 段落 | 空の行で分ける。1 回の改行は、そのまま改行 |
| 太字 | `**太字**` |
| 箇条書き | `- 一`・`1. 一`。中にもう 1 段だけ（2 文字以上の字下げ） |
| 表 | `\| 見る所 \| A \| B \|` と `\| --- \| --- \| --- \|`。セルの中は太字とリンクだけ |
| 注意の枠 | `:::note`（知っておくこと）か `:::warning`（間違えやすいこと）で始め、`:::` で閉じる |
| 区切り線 | `---` |
| ほかの記事 | `[題名](knowledge:KN-7Q3KD9XM)` |
| Web のページ | `[名前](https://…)` |
| 写真 | `![説明](figure:KF-2M8XQ4RT)` を 1 行に 1 枚。続く行の写真は横に並ぶ |

- 印を字として出すときは前に `\` を付ける（`\*`・`\[`・`\|`）
- `<` と `>` は全角で保存する（ArcGIS が HTML とみなして断るため）。引用の `>` と HTML のタグは使わない
- 斜体・取り消し線・コードは使わない（印がそのまま字になる）
- 「実例に追加」は、見出し「実例」の写真の最後に足す。見出しがなければ本文の終わりに作る

## 窓口

`mikage/input/knowledge/…`（`mikage/core/dash_inputs/knowledge.py`。中身は `mikage/core/knowledge/desk.py` の `KnowledgeDesk`）。できないことは 400 と理由の文。書き込みの答えには、書いた表の URL（`wrote`）と、あれば知らせる文（`note`）が付く。日時はすべて ms。

### 読む

| アドレス | 問い合わせ | 答え |
| --- | --- | --- |
| `home` | | `user`・`manager`（担当「管理者」か）・`now`・`note`・`people: [{user, name}]`・`kinds: [{id, name, about, approval, reviewMonths, template}]`・`reviewMonths`（選べる間隔）・`classes: [{id, path, aliases, members: [{id, name, aliases}]}]`・`levels`（機密区分を持つか）・`attachments`（写真が使えるか）・`fileMax`・`records`（観測記録があるか） |
| `list` | | `now`・`articles: [Article]`（しまった記事も、本文つき。検索はページがする）・`mine: [Revision]`（自分の下書き・承認待ち・差し戻し）・`waiting: [Revision]`（自分が承認する版）。`mine` と `waiting` に本文はない |
| `article` | `id` | `article: Article`（公開前は `null`）・`revisions: [Revision]`（公開した版、新しい順、本文なし）・`mine: Revision`（本文つき。なければ `null`）・`waiting: [Revision]`（本文つき）・`figures: [Figure]`・`specs: [{id, name, specs: [{name, text}]}]`（つながる分類・個体の今の諸元）・`can: {publish, decide, archive, manager, check}` |
| `specs` | `links`（`CLASS:<分類の ID>` か `MEMBER:<個体の ID>`。いくつでも） | `specs`（`article` のものと同じ形。保存する前の記事に今の諸元を出すため） |
| `revision` | `id`、または `article` と `revision` | `Revision`（本文つき） |
| `figure` | `id` | `name`・`type`・`data`（base64） |
| `for` | `kind`（候補の種別のときは複数）・`member` | `articles: [Article と why・about]`（近い順） |
| `uncovered` | | `days`・`classes: [{id, path, count, above}]` |
| `records` | `kind`・`member` | `records: [{id, name, kind, image, imageName, time, satellite, confidence, lon, lat, span, file, px, py, level}]`（新しい順に 120 件まで）・`cut`。切り抜きの見本は `mikage/view/obs_flow/chip` |
| `notices` | | `items: [{id, kind, article, title, by, at, text}]`。`text` は「承認待ち: 変更の内容」「差し戻し: 理由」。`kind` は `WAITING` 承認待ち・`RETURNED` 差し戻し・`APPROVED` 承認されて公開（14 日）・`REVIEW` 見直しの時期 |

### 書く

| アドレス | 送るもの | 答え |
| --- | --- | --- |
| `draft` | `id`（記事の ID。新しい記事はページが作る）・`base`・`kind`・`title`・`summary`・`body`・`links: [{kind, id}]`・`reviewMonths`・`level`・`note` | `article`・`draft`（版の ID）・`at` |
| `discard` | `id`（記事） | 自分の下書きを消す |
| `save` | `draft` と同じものと `over` | `{state: "PUBLISHED" か "WAITING", article, revision}`、または `{conflict: {article, revision, by, at, note}}`。公開すると自分の下書きはその版になる |
| `withdraw` | `id`（記事） | 承認待ちを取り下げて下書きに戻す |
| `decide` | `id`（版）・`action: "approve" か "return"`・`note`（差し戻しは必須）・`over` | `save` と同じ |
| `checked` | `id` | `checkedBy`・`checkedAt`・`reviewAt` |
| `archive` | `id`・`archived` | |
| `manager` | `id`・`user`（空なら担当「管理者」の人だけ） | `manager` |
| `figure_add` | `article`・`id`（`KF-` と 8 文字。ページが作る）・`name`・`data`（base64、PNG・JPEG・GIF、10 MB まで）・`level` | `figure: Figure` |
| `figure_from_obs` | `article`・`id`・`obs`（記録の ID）・`span`（切り抜く幅、m） | `figure: Figure`。MIKAGE が画像を切り抜き、撮像日時・衛星・種別・場所・機密区分を入れる |
| `example` | `figure_from_obs` と `caption` | `save` と同じ答えと `figure`。「実例」に足した版をすぐ公開する |

- 答えが届かずに同じものを送り直しても、2 つにはならない（`save` は版と中身、写真は ID で見分ける）
- 記事・写真の新しい ID は、頭の `KN-`・`KF-` と、`0123456789ABCDEFGHJKMNPQRSTVWXYZ` から 8 文字（`mikage/core/dashboard_text.py` の `new_id`、ページは `newId`）

### 型

```ts
interface Link { kind: "CLASS" | "MEMBER"; id: string; name: string; of?: string; gone?: true } // name: 今の名前。of: 個体の分類
interface Article {
  id: string; kind: Kind; title: string; summary: string; body: string; links: Link[]; level: string;
  manager: string; firstBy: string; firstAt: number | null; by: string; at: number | null; // by: 今の版を書いた人
  reviewMonths: number; reviewAt: number | null; checkedBy: string; checkedAt: number | null; archived: boolean; revision: number;
}
interface Revision {
  id: string; article: string; state: "DRAFT" | "WAITING" | "RETURNED" | "PUBLISHED"; revision: number; base: number;
  kind: Kind; title: string; summary: string; body?: string; links: Link[]; reviewMonths: number; level: string; note: string;
  by: string; at: number | null; decidedBy: string; decidedAt: number | null; decidedNote: string;
}
interface Figure {
  id: string; article: string; file: string; obs: string; image: string; imageTime: number | null; satellite: string;
  sensorType: string; place: string; kind: string; by: string; at: number | null; level: string;
}
```

## 核

`mikage/core/knowledge/`（QGIS なしで動く）。外からは `api.py` だけを使う。

| ファイル | すること |
| --- | --- |
| `tables.py` | 設定の `knowledge` と、4 つの表の属性名 |
| `store.py` | 表の読み書き（役割で） |
| `desk.py` | `KnowledgeDesk`: 窓口の中身すべて（公開・承認・写真・通知） |
| `classes.py` | 分類と個体を ID で引く。諸元と、その比較 |
| `find.py` | どの記事を出すか、分類のルール、記事のない分類 |
| `records.py` | 記録から写真を足すときの幅・場所・センサー |
| `markdown.py` | 本文を読む。QGIS の窓の HTML（`html_of`） |
| `words.py` | 種類とひな形、状態、引用の書き方 |

QGIS からは `KnowledgeDesk` を同じように作る（主スレッドの外で）。記録フォームは分類を選ぶたびに調べるので、`index()` の答えを持っておき、`fitting(index, classes, 種別, 個体の ID)` をサーバーに聞かずに呼ぶ。
