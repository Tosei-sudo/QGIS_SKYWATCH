# チケット管理

プロジェクトごとにチケットを作り、担当・状態・期限を決めて終わらせるまでを 1 か所で進める機能（2026-12-27 に追加。tsudo「世のエンタープライズ級のチケット管理ツールぐらいの機能は欲しい」「プロジェクト単位にした上で、プロジェクトごとにチケット作れるチームを決める(もしくは全員)にして、状態のリストもプロジェクトごとに決められるように」「プロジェクトは誰でも作れるように」「不具合要望連絡ドックを全員に出して、そこから入れたらチケットに起こる」）。開発管理・業務管理・AI 管理などに使う。

- **画面**: 統合データ分析（ブラウザ）の画面「チケット」（[Tosei-sudo/mikage-analysis](https://github.com/Tosei-sudo/mikage-analysis) の `src/tickets/`）と、QGIS のドック「不具合・要望の連絡」（`mikage/ui/ticket_dock/`、全員に出る）
- **書くのは MIKAGE だけ**: ページは入力の窓口 `mikage/input/tickets/…`（`mikage/core/dash_inputs/tickets.py`）に頼む。ドックは同じ核（`mikage/core/tickets/`）を直接使う
- **データ**: Esri の表 10 個（[テーブル定義](../admin/esri-tables.md#tbl_ticketチケット)）。設定ファイルの [`tickets`](../admin/config-file.md) に書くと使える。なければタブもドックも出ない
- **添付ファイル**: `TBL_TICKET` の ArcGIS の添付。サービスで添付が使えない（`hasAttachments` が false）ときは、添付の欄だけが出ない

## 決まり

| だれが | できること |
| --- | --- |
| 全員 | プロジェクトを作る（作った人が最初の管理者）。見えるチケットを読む・コメントする・ウォッチする。自分の検索を保存する |
| 作れる人（プロジェクトごとに全員かチーム） | チケットを作る。「不具合・要望の連絡」ドックからは、`feedbackProject` のプロジェクトに全員が送れる |
| 報告した本人 | 自分のチケットの題名・内容・影響・機密区分・添付を直す（完了まで） |
| 進める人（プロジェクトごとに全員かチーム）・管理者・担当の本人 | 状態・担当・優先度・期限・計画などを変える。つながり・作業時間を足す |
| 管理者 | プロジェクトの設定・状態・種類・部品・目標の時間・自動化などを変える。コメントを消す |
| 開発者グループ | どのプロジェクトも管理者と同じ（管理者がいなくなったときのため） |

- チームは今ある「チーム」（`TBL_REQUEST_GROUP`）を `TEAM_ID` で持つ。選んだチームの下のチームの人も入る
- 「見られる人」を絞ったプロジェクトは、進める人と、報告した本人・担当・ウォッチしている人にだけ出す。画面で隠すだけで、ArcGIS のサービスに直接つなぐと読める。統合データ分析の「SQL・地図」「ダッシュボード」でもチケットの表（ウォッチと設定を除く 8 表）を読める
- 状態の名前と並びはプロジェクトごと。どの状態も区分（`TODO` 未着手・`DOING` 進行中・`DONE` 完了）を 1 つ持ち、プロジェクトをまたぐ集計・期限切れ・目標の時間は区分で決まる
- 状態の区分か「目標の時間を止める」を変えて保存すると、その状態のチケットの区分（`STATE_CLASS`）・完了した時刻・目標の時間も直し、履歴に「状態の区分の見直し: 進行中 → 完了」を残す（自動化は動かない）。前から合っていないチケットも、状態のリストを保存したときに直る
- 機密区分は[下](#機密区分)
- 番号 `TKT-000001` は全プロジェクトの通し。別のプロジェクトへ移しても変わらない
- 同時に直したとき: 重ならない項目はどちらも残す。同じ項目を別の値にしたときは書かずに、相手の値を見せて選んでもらう（`conflict`）

## 機密区分

設定ファイルに `classification` があるとき、チケット 1 件ごとに[機密区分](../admin/operations.md#1-件ごとの機密区分)（レベルと情報の種類）を持つ（2026-12-27、tsudo「チケット、機密区分対応してる？」→「1 件ごとに付けて明日載せる」）。中の値は `Row.level`（`レベル//種類,種類` の文。`""` は表 `TBL_TICKET` の区分のまま）、表では `SECURITY_LEVEL`・`SECURITY_CATEGORY` の 2 列。

- 登録する人・報告した本人（完了まで）・進める人が選ぶ。**下限**は、表の区分・親チケットの区分・添付のファイル名の印（`【極秘・営業】画面.png`）を重ねたもの。下限より下を選ぶと下限になり、`note` で伝える
- 添付を付けると、その印の区分までチケットが上がる（変更の記録に「添付の区分」）。QGIS の画面のキャプチャは、撮ったときの画面の区分。添付を消しても下がらない（人が下げる）
- 親チケットの区分を後から上げても、前からあるサブチケットは変わらない。次にサブチケットの区分か親を変えたときに合わせる
- コメントと本文の中身からは決めない

**プロジェクトごとの上限**（tsudo「プロジェクトごとに最大の機密区分を入れましょう」）: `Project.maxLevel`（レベルの符号か名前。`""` は上限なし。表では `SECURITY_LEVEL_MAX`）。プロジェクトの設定で管理者が決める。

- 上限を超えるチケットは登録・変更できない。ほかのプロジェクトから移すこともできない。上限を超える印の付いた添付とキャプチャは送る前に断る。理由の文が返る
- 上限は**レベルだけ**で決まる。情報の種類は問わない
- 上限を超えるチケットがすでにあるときは、その上限にできない（件数と番号を返す）。先にチケットの区分を下げるか、ほかのプロジェクトへ移す
- 表の区分より低い上限は、表の区分になる（どのチケットも表の区分より下にならないため）
- 上限の区分が設定ファイルの一覧から消えたときは、上限を選び直すまで登録と、区分を上げる変更ができない

印と記録だけで、閲覧は止めない。印は[運用](../admin/operations.md#1-件ごとの機密区分)のとおり、CSV・添付の保存・修正の依頼文・リリースノートに付く。

## 窓口（`mikage/input/tickets/…`）

ページは `inputCall("tickets/…", body?)`（GET は body なし）で呼ぶ。時刻はすべてエポックのミリ秒。できないことは 400 と文（`{"error": {"message"}}`）で返り、ページはその文をそのまま出す。書いた答えの `wrote` は書いた表の URL。チケットは書けたのに記録だけ書けなかったなど、伝えることがあるときは `note`（文）が付く。

書いたのに答えが届かないことがある（通信断・時間切れ）。ページは同じ `newId`・`revision` で頼み直し、MIKAGE は 2 つ作らずに、**最後に送られた内容**で、残っていたこと（番号・履歴・自動化・通知・サブチケット・プロジェクトの選択肢）まで済ませる。登録まで済んでいたチケットは、題名と内容だけ送られたものに直し、ほかの人が先に変えていたらそのままにして `note` で伝える。設定とプロジェクトは、前に送ったものと同じなら `revision` が古くても断らない。

| 方法と道 | 送るもの | 答え |
| --- | --- | --- |
| GET `home` | | `Home`（下） |
| GET `list?since=` | `since`: 前の答えの `at`。その後に変わった行だけ | `{ rows: Row[], gone: id[], at, cut }`（見られるチケットの、未完了すべてと、最近 90 日に動いた完了。5000 件まで。絞り込み・並べ替えはページがする）。`since` なしなら全部 |
| GET `ticket?id=` | `TK-…` か `TKT-000123` | `Whole`（下） |
| POST `save` | `{ id, revision, set, note? }`。新しいとき `{ newId, project, set, template? }` | `{ ticket: Row, wrote }`。同じ項目がぶつかると `{ conflict: Conflict[], ticket: Row }`（書いていない。`revision` を答えの値にして送り直すと上書き） |
| POST `bulk` | `{ ids, set, addLabels?, removeLabels?, note? }`（500 件まで） | `{ rows: Row[], refused: [{ id, no, why }], wrote }` |
| POST `comment` | `{ newId, ticket, body, files?: number[] }`（本文の `@ユーザー名` が指名） | `{ comment: Comment, wrote }` |
| POST `comment_edit` / `comment_delete` | `{ id, body }` / `{ id }` | `{ wrote }` |
| POST `attach` | `{ ticket, name, type, data, level? }`（`data` は base64。1 ファイル 10 MB まで。`level`: 中身の[機密区分](#機密区分)が分かるとき） | `{ file: File, wrote }` |
| GET `file?ticket=&id=` | | `{ name, type, data }`（base64） |
| POST `detach` | `{ ticket, id }` | `{ wrote }` |
| POST `link` | `{ newId, ticket, type, to? , item?: { kind, id, name } }`（`to` は `TK-…` か番号） | `{ wrote }` |
| POST `unlink` | `{ id }` | `{ wrote }` |
| POST `watch` / `read` / `same` | `{ ticket, on }` / `{ ticket, told? }`（`told`: 未読の通知がある。ウォッチしていないチケットは、これがあるときだけ既読を覚える） / `{ ticket }` | `{ watching }` / `{}` / `{ count }` |
| POST `work` / `work_delete` | `{ newId, ticket, at, hours, note? }` / `{ id }` | `{ spent, wrote }` |
| POST `approval` | `{ ticket, action: "request" \| "approve" \| "return", note? }`（差し戻しは `note` が必須） | `{ ticket: Row, wrote }` |
| POST `project_save` | `{ id?, newId?, revision?, set, template?, options?: Option[], moves?: { 消す状態の ID: 移す先の ID } }`（`options` は残す選択肢の全部。`id` のない行は足す） | `{ project: Project, options: Option[], wrote }` |
| POST `plan_save` / `plan_delete` | `{ id?, newId?, project, set }` / `{ id }`（入っていたチケットは計画なしに戻る） | `{ plan: Plan, wrote }` / `{ wrote }` |
| POST `plan_finish` | `{ id, to? }`（終わらなかったチケットの移し先の計画。なければ計画なし） | `{ plan, moved, wrote }` |
| POST `setting_save` / `setting_delete` | `{ id?, newId?, revision?, project, type, set: { name?, body?, active?, shared?, order? } }` / `{ id }` | `{ setting: Setting, wrote }` / `{ wrote }` |
| GET `notices` | | `{ items: Notice[], unread, at }`（30 日分、200 件まで） |
| POST `notices_read` | `{ at }`（この時刻までを読んだことにする） | `{}` |
| GET `similar?project=&code=&key=&title=` | 同じエラー（`key`、なければ `code`）か、題名の近い未完了のチケット | `{ rows: Row[] }`（5 件まで。`feedbackProject` のものは「見られる人」に関係なく出す） |
| POST `draft` | `{ project, text }`（貼った文章。1 万 5 千字まで） | `{ set, read: [{ field, words }], dropped: string[], notes: string[] }`（[文章から仮入力](#文章から仮入力)。何も書かない。`set` は `title`・`body` と、文に手がかりのあった `kind`・`part`（ID）・`priority`・`due`（`"2026-12-29"`）・`assignee`・`errorCode`・`level`） |
| GET `search?q=` | 語（空白で区切るとすべて含む） | `{ hits: [{ id, where: "title" \| "body" \| "comment", text }], rows: Row[] }`（番号・題名・内容・コメントから。200 件まで） |
| GET `report?project=&from=&to=` | `project` なしは見られる全部 | `Report`（下） |
| GET `burndown?plan=` | 計画の ID | `{ days: [{ at, open, ideal, hours }], total, done }` |
| GET `brief?ticket=` | | `{ name, text, level }`（修正の依頼文。Markdown。`level` は中に出るチケットの機密区分のうちいちばん高いもの） |
| GET `release_notes?plan=` | | `{ name, text, level }`（リリースに入った完了のチケットを種類ごとに。Markdown。`level` は同じ） |

```ts
type Home = {
  user: string; developer: boolean; now: number;
  people: { user: string; name: string }[];              // 名前: 利用者の表の記録者名、なければユーザー名
  teams: { id: string; name: string; parent: string; mine: boolean }[];
  projects: Project[]; options: Option[]; plans: Plan[]; settings: Setting[];
  templates: { id: "DEV" | "WORK" | "AI" | "EMPTY"; name: string; about: string; options: Option[] }[];
  feedbackProject: string; attachments: boolean; fileMax: number;
  levels: boolean; maxLevels: boolean;                   // チケットの機密区分・プロジェクトの上限を使えるか（設定の classification と表の列）
  notices: boolean; noticeGroup: boolean;                // 汎用通知（自動化の「知らせる」）・その宛先の「開発者グループ」を使えるか（設定の notices・configItem.group）
};
type Project = {
  id: string; name: string; description: string; color: string; template: string; owner: string; managers: string[];
  createAll: boolean; createTeams: string[]; workAll: boolean; workTeams: string[]; viewMode: "ALL" | "MEMBERS";
  maxLevel: string;                                      // 機密区分の上限（"" はなし）
  archived: boolean; order: number; revision: number; can: { create: boolean; work: boolean; manage: boolean };
};
type Option = {
  id: string; project: string; type: "STATE" | "KIND" | "PART"; name: string; color: Color; order: number; active: boolean;
  stateClass?: "TODO" | "DOING" | "DONE"; limit?: number | null; pauses?: boolean;      // 状態だけ
};
type Color = "gray" | "blue" | "orange" | "purple" | "green" | "red" | "teal" | "pink";
type Row = {
  id: string; no: string; project: string; title: string; kind: string; state: string; stateClass: "TODO" | "DOING" | "DONE";
  priority: "URGENT" | "HIGH" | "MIDDLE" | "LOW"; impact: "" | "STOP" | "HARD" | "MINOR"; assignee: string; reporter: string; reportedAt: number;
  part: string; labels: string[]; start: number | null; due: number | null; foundVersion: string; fixedVersion: string;
  parent: string; sprint: string; release: string; estimate: number | null; spent: number | null; rank: number;
  responseDue: number | null; respondedAt: number | null; resolveDue: number | null; closedAt: number | null; pausedAt: number | null;
  approval: "" | "NEEDED" | "WAITING" | "APPROVED" | "RETURNED"; errorCode: string; sameCount: number;
  custom: { [項目の ID: string]: unknown }; activityAt: number; revision: number;
  level: string;                                           // 機密区分（"" は表の区分のまま）
  unread: boolean; watching: boolean; blocked: boolean;    // blocked: 先に終わらせるチケットが未完了
  blockedBy: string[];                                     // 先に終わらせるチケットの ID（完了したものも。見られないものは除く）
};
type Whole = {
  ticket: Row & { body: string; context: Context | null };
  comments: Comment[]; changes: Change[]; links: Link[]; children: Row[]; works: Work[]; files: File[];
  approvals: { user: string; at: number; note: string }[]; // 今回の申請のあとに承認した人
  watchers: string[]; same: boolean;                       // same: 自分が「自分も同じ」を押した
  can: { edit: boolean; work: boolean; manage: boolean; approve: boolean; request: boolean };  // edit: 題名・内容・影響・添付
  moves: string[];                                         // 今の状態から進める状態の ID（「進める順番」の設定から）
};
type Context = { version?: string; qgis?: string; os?: string; error?: string; detail?: string; image?: { id: string; name: string }; log?: string[]; screen?: string };
type Comment = { id: string; author: string; body: string; at: number; editedAt: number | null; mentions: string[]; files: number[]; mine: boolean; canDelete: boolean };
type Change = { id: string; action: "CREATE" | "UPDATE" | "LINK" | "ATTACH" | "REQUEST" | "APPROVE" | "RETURN" | "SAME" | "AUTO"; actor: string; at: number; note: string; changes: { field: string; label: string; from: string; to: string }[] };  // from・to は画面の文
type Link = { id: string; type: "BLOCKS" | "DUPLICATE" | "RELATED" | "ITEM"; direction: "out" | "in"; ticket: Row | null; item: { kind: string; id: string; name: string } | null; user: string; at: number };
type Work = { id: string; user: string; at: number; hours: number; note: string; mine: boolean };
type File = { id: number; name: string; type: string; size: number };
type Plan = { id: string; project: string; type: "SPRINT" | "RELEASE"; name: string; goal: string; start: number | null; end: number | null; status: "PLANNED" | "ACTIVE" | "DONE"; notes: string; order: number };
type Setting = { id: string; project: string; type: string; name: string; owner: string; shared: boolean; active: boolean; body: object; ranAt: number | null; order: number; revision: number };
type Conflict = { field: string; label: string; mine: string; theirs: string; by: string; at: number };
type Notice = { id: string; ticket: string; no: string; title: string; project: string; kind: "ASSIGN" | "MENTION" | "COMMENT" | "STATE" | "APPROVAL" | "CREATE" | "CHANGE" | "DUE" | "RULE"; by: string; at: number; text: string; unread: boolean };
type Report = {
  days: { at: number; created: number; closed: number; todo: number; doing: number; done: number }[];   // 日ごと。todo・doing・done はその日の終わりの件数
  open: number; created: number; closed: number; overdue: number; reopened: number;
  leadHours: { median: number | null; p90: number | null };                                             // 報告から完了まで
  sla: { response: { met: number; missed: number }; resolve: { met: number; missed: number } };
  by: { [軸: "kind" | "part" | "priority" | "assignee" | "state" | "label" | "project"]: { key: string; name: string; open: number; closed: number }[] };
  hours: { user: string; hours: number }[];
  velocity: { plan: string; name: string; done: number; hours: number }[];
  errors: { code: string; tickets: number; same: number }[];
};
```

`set` に書ける項目: `title`・`body`・`kind`・`state`・`priority`・`impact`・`assignee`・`part`・`labels`（配列）・`start`・`due`・`foundVersion`・`fixedVersion`・`parent`・`sprint`・`release`・`estimate`・`rank`・`level`・`project`（移す）・`custom`（変える項目だけの `{ID: 値}`）・`context`・`errorCode`・`errorKey`（新しいときだけ）。空にするのは `null` か `""`。`rank` は小さいほど上で、間に入れるときは前後の平均を送る。開始 `start` はその日の 0:00:00、期限 `due` はその日の 23:59:59（ページの「時刻の表示」の時間帯。計画の `start`・`end` も同じ）で、期限切れは `due < 今`。

ページが保存の前に聞くこと（窓口は断らない。2026-12-28）: 未完了のサブチケットを残して完了にする・期限に過去の日付を入れる。条件（`if`）のない自動化は、作る窓に「すべてのチケットに効く」と出す。

ページは、`mikage/config` の答えの `tickets`（設定ファイルに `tickets` があるとき true）でタブを出すかを決める。

## 文章から仮入力

届いたメール・チャット・メモの文章を「新規チケット」に貼ると、題名・内容・種類などを仮に入れる（2026-12-28。tsudo「チケットの発行時に、フリーテキストからタイトルや本文を仮入力できる？」「それがどの区分なのかも見分けてくれると嬉しい」→「内容は元の文章のまま」）。統合データ分析だけ（ドックにはない）。登録は人が「作成」を押したとき。貼った文章は保存せず、監査ログにも残さない。

2 段で読む。

1. **言葉の手がかり**（窓口 `draft`。`mikage/core/ticket_draft.py`。すぐ返る。生成 AI の設定がなくても使える）

   | 欄 | 読み方 |
   | --- | --- |
   | 内容 | 元の文章のまま。前のあいさつ・名乗り・宛名、後ろの「よろしくお願いします」と署名、メールの差出人などの行だけを除き、除いた文は画面に出す。「佐藤です。」は利用者の表にいる人の名前のときだけ除く（「真っ白です。」のような用件を落とさないため） |
   | 題名 | メールの「件名」（Re: などは除く）。なければ最初の文 |
   | 種類 | 「エラー」「ほしい」「教えて」「毎月」などの語と、種類の名前。手がかりがなければ入れない |
   | 優先度 | 「至急」「急ぎで」「優先度: 高」「急ぎません」など |
   | 期限 | 「12/29 までに」「金曜まで」「3 日以内に」など（撮像依頼の[依頼文から下書き](requests.md#依頼文から下書きrequestdraft)と同じ `core/text_request.py`） |
   | 担当 | 「担当は木村さん」「木村さんにお願い」「@kimura」。同じ名字の人が 2 人いれば入れず、そう出す |
   | 部品 | 名前が文にあり、1 つに決まるとき |
   | エラーコード | `E305`（MIKAGE のエラー番号）・`ORA-01438`。近いチケットも同じコードで探す |
   | 機密区分 | 【秘・営業】【極秘】のような印、「区分は秘密」、名前だけの行。【注意】だけの見出しは区分と読まない。**推測はしない**。プロジェクトの上限より上なら入れず、そう出す |

2. **生成 AI**（POST `mikage/ticket-draft` `{ text, kinds: 種類の名前[], title? }` → `{ kind, title }`。`{ kinds, prime: true }` は先読み。`textAssist.tasks.ticketDraft` にモデルがあり、使う人が「生成 AI の機能」を入れているとき。ページには `mikage/config` の `ticketDraft` で知らせる）
   - 種類: プロジェクトの種類から 1 つ（ほかの答えは返らない）
   - 題名: 30 字ほどの要約。文にない数字・英単語が入った題名は使わず、最初の文のまま。件名のあるメールには頼まない
   - 監査ログは種類 `chat`・`ticketDraft`（モデル・秒数・種類だけ）

測った値（sarashina2.2 3B の int4、4 コアの CPU・3 スレッド、自作の見本 69 件）: 種類は 65 件が正解（言葉の手がかりだけだと 47 件）で約 1 秒（欄を開いたときに先読みするため）、題名は約 5.5 秒。部品を選ばせると 15 件中 7 件しか当たらず、内容を箇条書きにさせると 6 件中 1 件で事実が変わった（「4 件直した」→「4 件発生」）。だから部品は名前で読み、内容は元の文章のままにする。

ページの決まり（mikage-analysis の `src/tickets/from-text/`）: 入れるのは空の欄だけで、人が入れた欄は変えない。仮入力した欄は黄色で、直すと色が消える。「元に戻す」で黄色の欄だけを空にする。進める権限のない人には優先度・担当・期限を入れない。貼った文章はページを閉じるまで（ブラウザには残さない）。

## 設定の中身

`TBL_TICKET_SETTING` の `DEFINITION`（窓口の `Setting.body`）。1 プロジェクトに 1 行のもの（`SLA`・`FLOW`・`FIELD`・`APPROVAL`）は、`setting_save` が前の行に上書きする。

| 種類 | 中身 |
| --- | --- |
| `SLA` 目標の時間 | `{ hours: { from: "09:00", to: "18:00", days: [1,2,3,4,5], holidays: ["2026-12-29"] }, targets: { URGENT: { response: 60, resolve: 480 }, HIGH: …, MIDDLE: …, LOW: … } }`（分。営業時間で数える。`days` は 1 = 月 … 7 = 日。書かない優先度は目標なし） |
| `FLOW` 進める順番 | `{ moves: { "<状態>": ["<進める状態>", …] } }`（行のない状態からはどこへでも） |
| `FIELD` 項目 | `{ fields: [{ id: "F1", name, type: "text" \| "long" \| "number" \| "date" \| "choice" \| "multi" \| "check" \| "person", choices?: [], kinds?: [種類の ID], help? }], required: { "*": ["assignee"], "<状態>": ["due", "custom:F1"] }, hidden: ["impact"] }`（`required` は、その状態に入るとき。`*` は作るとき） |
| `APPROVAL` 承認 | `{ kinds: [] , states: ["<この状態に入る前に要る>"], users: [], teams: [], count: 1, self: false }`（`kinds` が空なら全種類。`count`: 要る人数。`self`: 申請した本人も承認できる） |
| `RULE` 自動化 | `{ on, data?, state?, days?, since?, if: [{ field, op: "is" \| "not" \| "in" \| "has" \| "empty" \| "filled", value? }], then: [{ do: "set", field, value } \| { do: "label", value } \| { do: "comment", text } \| { do: "watch", users: [] } \| { do: "notify", users: [], teams: [], developers: false }] }`（`notify` は[汎用通知](#汎用通知notices)。`on` と `data` は[自動化](#自動化)のきっかけ。`since` は窓口が付ける） |
| `TEMPLATE` チケットのテンプレート | `{ set: { … }, children: [{ title, … }] }` |
| `REPEAT` 繰り返し | `{ every: "DAY" \| "WEEK" \| "MONTH", n: 1, days?: [1,3], day?: 15（-1 は月末）, at: "09:00", from: ms, until?: ms, dueDays?: 3, set: { title, … }, children: [] }` |
| `SEARCH` 保存した検索 | ページが決める（`{ view, filter, sort, … }`）。`project` が空なら全プロジェクト。`shared` で全員に出る |

## 自動化

きっかけ（`on`）が起きたとき、条件（`if`）がすべて当てはまれば動作（`then`）をする。状態も動作の 1 つなので、いろいろな操作から状態を進められる（2026-12-27、tsudo「イベントトリガー的に様々な操作から状態を自動で遷移させられたら」）。決めるのはプロジェクトの管理者で、設定しなければ何も動かない。

| きっかけ `on` | いつ | 見つけるもの |
| --- | --- | --- |
| `CREATE`・`STATE`（`state` に入ったとき。なければどの状態でも）・`ASSIGN`・`COMMENT` | 作られた・状態が変わった・担当が変わった・コメントが付いた | その保存 |
| `APPROVED`・`RETURNED` | 要る人数の承認がそろった・差し戻された | その保存 |
| `REPLY` | 報告した人（「自分も同じ」の人は含まない）がコメントした。`COMMENT` も一緒に起きる | その保存 |
| `ATTACH`・`WORK` | 添付が付いた（報告した本人が作ってから 10 分以内に付けたものは、送信の続きとみなして数えない）・作業時間が記録された | その保存 |
| `CHILDREN`・`UNBLOCKED` | サブチケットがすべて完了した（親で動く）・先に終わらせるチケットがすべて完了した（待っていた方で動く） | 最後の 1 件を人が完了にした保存 |
| `OVERDUE`・`STALE` | 期限を過ぎた・`days` 日動いていない | [定期処理](#定期処理タスクスケジューラ) |
| `DATA`（`data` で選ぶ） | つないだ MIKAGE のデータが動いた（下） | [定期処理](#定期処理タスクスケジューラ)。`TRAINED` だけは学習した QGIS |

| `data` | いつ | チケットの「つながり」 |
| --- | --- | --- |
| `SHOT`・`MISSED` | 出力履歴が撮像済み・未撮像になった | 撮像依頼 |
| `READ` | 判読済みにした（`TBL_IMAGE_DONE`） | 画像。撮像依頼なら、その依頼で撮れた画像 |
| `OBSERVED`・`DETECTED` | 観測記録が登録された・AI の検出結果が観測記録に転記された | 同じ |
| `EDITED`・`REPORTED` | 観測記録が修正された・通報された | 観測記録 |
| `TRAINED` | 「AI 学習（物体検出）」が終わった | つながりではなく、学習の詳細パラメータ「終わりを知らせるチケット」の番号 |

- 上から順に動き、後の自動化は前の自動化が変えた値を見る。1 つのきっかけで 1 回りだけで、自動化の変更からほかの自動化は始まらない（回り続けないように）。自動化で完了になったチケットは `CHILDREN`・`UNBLOCKED` を起こさない
- 状態の変更は最後にする。進める順番（`FLOW`）・必須の項目（`FIELD`）・承認（`APPROVAL`）に反するときは状態だけ変えず、ほかの動作はする。人の保存は断らない。履歴（`TBL_TICKET_HISTORY` の `AUTO`）に自動化の名前と、中止した理由を残す
- 自動化が入れる部品・種類・スプリントなどが設定から消えているときは、その項目だけ入れず、ほかの動作はする。履歴に「自動化の「部品」の変更は中止: 部品がこのプロジェクトになし」を残す。テンプレートも同じで、入れなかった項目は `note` で伝える。繰り返しは `scheduled_tickets.py` の出力に理由が出て、直すまで作らない
- `DATA` は終わっていないチケットだけ。つないだ時刻と、自動化を作った時刻（`since`）より後の動きだけを見る（前からある記録で一斉に動かないように）。同じ動きでは自動化ごとに 1 回だけで、動いたことは変更の記録の `{ field: "data", to: "SHOT:<依頼>:<日>", rule: "<自動化>" }` で覚える
- 撮像済み・未撮像の時刻は出力履歴の行の更新の時刻（`UPDATED_DATE`。なければ対象日の終わり）。撮像依頼は 1 日に 1 回
- 依頼・記録・通報の保存には何も足していない。元の保存がチケットの処理を待つことも、チケットの表が読めないために失敗することもない
- 終了したプロジェクトでは動かない

## 定期処理（タスクスケジューラ）

繰り返しのチケットと、`OVERDUE`・`STALE`・`DATA` の自動化は、QGIS を起動しない外部ツールがまとめて見つける（2026-12-27、tsudo「定期的な確認は利用者が多いと色々問題がありそうだから、外部ツールで、今の登録状況リンクスクリプトみたいな感じで実装して」）。開いている MIKAGE とページは確かめない。[定期照合](requests.md#定期照合タスクスケジューラ)と同じ作りで、別のツール。**登録するまで、繰り返しと時間・データの自動化は動かない**。ほかのチケット管理の機能は、登録しなくても動く。

- 実行するもの: プラグインのフォルダの `scheduled_tickets.py`（中身は `mikage/core/tickets/ticket_job.py`）。QGIS の Python で動かす
- 1 台だけに登録する。2 台で同時に動いても、繰り返しのチケットは 1 つになる（ID を設定と日から決めるため）が、自動化のコメントは 2 つ付くことがある
- 読むもの: 設定の表と選択肢、`OVERDUE`・`STALE` は対象のチケットだけ、`DATA` はつながりのある終わっていないチケットと、つないだ ID の行だけ（20 件ずつまとめて聞く）。その種類の自動化がなければ聞かない
- 消すもの: 30 日より古い[汎用通知](#汎用通知notices)の行（`notices` があるとき）
- 送るもの: [通知のメール](#通知のメールnoticesmail)（`notices.mail` があるとき。直前 24 時間のコメント・変更の記録・撮像依頼の承認の記録と、期限の近いチケットを読む）
- 書くもの: チケット・変更の記録・コメントと、設定の行の `RAN_AT`（動いたときと、動かなくても 1 時間ごと）。統合データ分析の設定の画面は、`RAN_AT` が 2 時間より古いと「定期処理が動いていない」と出す
- 止まっていた分: 繰り返しは止まっていた間の回をすべて、期限切れ・動きなしは前の回からの分を、次に動いたときにする
- サインイン・通信・多重起動・ログ・終了コードは[定期照合](requests.md#定期照合タスクスケジューラ)と同じ（`--user`・`--credential`・`--ca-file`・`--time-limit`（既定 15 分）・`--folder`・`--keep-days`・`--quiet`）。実行するアカウントには、チケットの表への書き込みと、依頼・出力履歴・画像・観測記録・AI の検出結果・通報の表を読む権限が要る
- 履歴に出る名前: タスクを実行するアカウント。`--editor 定期処理` のように決めた名前にもできる
- ログ: `%LOCALAPPDATA%\MIKAGE\scheduled_tickets\tickets-YYYYMMDD.log`。1 回ごとに「繰り返し 1 件を作成、期限・動きなしの自動化 0 件、データの自動化 2 件」と、実行できなかった設定の名前と理由

**登録の手順**（パスは環境に合わせる）:

1. 例 `C:\MIKAGE\tickets.bat`:

   ```bat
   @echo off
   call "C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat" "%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\mikage\scheduled_tickets.py" --config "\\fileserver\gis\mikage\config.json" --editor 定期処理 --quiet
   exit /b %ERRORLEVEL%
   ```

   日本語の名前を書くときは、バッチファイルを Shift_JIS（ANSI）で保存する。`--config` を省くとプラグインのフォルダの設定ファイル。タスクを実行するアカウントで一度コマンドプロンプトから `--quiet` なしで実行して、結果を確かめる
2. サインインが要るときは、[定期照合の手順 2](requests.md#定期照合タスクスケジューラ)と同じ資格情報を使う（`--credential MIKAGE`）
3. 5 分おきで登録する:

   ```bat
   schtasks /Create /TN "MIKAGE\scheduled_tickets" /SC MINUTE /MO 5 /TR "C:\MIKAGE\tickets.bat" /RU %USERDOMAIN%\%USERNAME% /RP
   ```

   撮像済みの判定は定期照合が書くので、定期照合を同じ PC で動かしているなら、`follow.bat` の `exit` の前にこのコマンドを足して続けて動かしてもよい
4. 動いているかは、ログか、統合データ分析の「チケット ▸ 設定 ▸ 自動化」の「最後の確認」で確かめる。[稼働の確認](uptime.md)を登録してあれば、止まったときにメールが届く

## 「不具合・要望の連絡」ドック

- 全員に出る（担当に関係なく。メニューの「使い方（ヘルプ）…」の上と、どの担当のツールバーにも）。`tickets` と `feedbackProject` が設定にあるときだけ。練習モードと練習版では出さない（練習の表に書いても、だれにも届かないため）
- 種類（プロジェクトの種類）・題名・内容・影響・機密区分（`classification` があるとき。付けるキャプチャとファイルの区分まで自動で上がる。プロジェクトの上限より上は出さない）・添付（画面のキャプチャ・ファイル・内容の欄への貼り付け）を入れて送ると、`feedbackProject` のプロジェクトのチケットになる。バージョン・開いている画像の ID・監査ログの直前の操作（今の QGIS の分だけ）を付ける。どれも送る前に「中身を表示」で見え、チェックで外せる
- 題名を入れると、似た題名の終わっていないチケットを出す。同じ報告があれば「自分も同じ」
- 画面のキャプチャは、エラーの「報告…」からのときだけ最初から付ける（ドックを開く前の QGIS の画面）。ファイルの名前の先頭は画面の機密区分。プロジェクトの上限を超えるときは付けず、理由をフォームに出す
- 送信に失敗したときは内容が残り、もう一度「送信」で同じチケットになる（`newId` が同じ）。チケットができて添付だけ失敗したときは「添付を再送」
- 下の「自分の報告」に、自分が送った連絡と「自分も同じ」を押したものの状態。表の区分より高いものは題名の頭に印。未読は太字。押すと内容・返信・状態の変化が開き、返信（ファイルも）を書ける。ドックを開いている間は 5 分ごとに読み直す
- 表の公開がまだのとき・送り先のプロジェクトがないときは、ドックの中に理由を出すだけで、ほかの機能は止めない

### エラーの「報告…」

- メッセージバーのエラー（エラーコード付き）の「対処法」の隣、ヘルプの「エラーコード一覧」をコードで開いたとき、MIKAGE のコードを通る Python のエラー（QGIS が出す「Python のエラー」のメッセージ）に付く（`mikage/ui/error_help.py`）
- 押すと、題名（エラーの文）・エラーコード・エラーの内容（Python のエラーはトレースバック）・画面のキャプチャを入れてドックを開く
- 同じエラーかどうかは `errorKey`（コードと、数字・引用符の中・パス・URL を除いた文の SHA-256 の先頭 16 文字。`mikage/core/feedback.py`）で見る。同じエラーのチケットがあれば「自分も同じ」を出す

### 通知のタブ「チケット」

- 「通知」ドックのタブ（`mikage/ui/ticket_feed.py`）。`tickets` が設定にあるときだけ。`notices` の 30 日・200 件までを新しい順に。未読は太字で、数はタブとツールバーの「通知（n）」に出る
- ダブルクリックか「開く」で「不具合・要望の連絡」に開いて既読にする（`feedbackProject` がないときはブラウザの「チケット」）。「すべて既読」はブラウザ側の既読と同じもの
- 開いている間は 2 分ごと。閉じていても 15 分ごとに読み、まだ知らせていないものをメッセージバーで 1 回だけ知らせる。QGIS を起動してから最初に読むのは 1〜7 分後（全員が一斉に読まないように人ごとにずらす）
- 「ブラウザで開く」の住所は `#tickets/TKT-000128`

## 汎用通知（`notices`）

起票などを、これから見てほしい人に知らせる（2026-12-28、tsudo「チケット切られたら通知とかほしい」「SDEに汎用通知テーブル用意する？」）。表 [`TBL_NOTICE`](../admin/esri-tables.md#tbl_notice通知) に、出来事 1 つを宛先ごとに 1 行ずつ書く（`mikage/core/notice_table.py`）。出る場所は今の通知のまま（「通知」ドックのタブ「チケット」・ツールバーの数・メッセージバー・ブラウザの「チケット」の通知）。設定ファイルの `notices` に表の URL を書くと使える。

| 出来事 | 宛先 |
| --- | --- |
| チケットが作られた | プロジェクトの管理者。`feedbackProject`（「不具合・要望の連絡」）は「開発者グループ」（`configItem.group`）の全員にも。きっかけ `CREATE` の自動化に「知らせる」があれば、その宛先にも（1 つの出来事としてまとめる） |
| 自動化の「知らせる」（`notify`） | 選んだ人（`users`）・チーム（`teams`、`TEAM_ID`）・開発者グループ（`developers`）。どのきっかけでも使える。内容は自動化の名前 |

- した本人には、名前では知らせない。同じ出来事は、管理者でグループにも入っている人にも 1 回だけ出る
- チケットを見られない人（プロジェクトの「見られる人」が「進める人だけ」など）には出ない
- テンプレートと繰り返しで一緒に作られるサブチケットは、親の 1 件だけ知らせる
- 書くのはチケットの保存の後。通知だけ失敗したときは「保存済み。通知だけ書き込みに失敗」と出し、チケットの保存は取り消さない
- 表も設定もないときは前と同じ通知が届く。返信・指名・担当・状態・承認・期限と、管理者への起票の通知は、これまでどおりチケットの表から作る（`notices.py`）ので、通知の表を読めないときも届く。そのときは「通知」ドックの下に理由を出す
- 開くと既読。ウォッチしていないチケットの既読は、`TBL_TICKET_WATCH` の `TICKET_ID` が `*` とチケットの ID の行に置く（チケットの ID だけの行にすると、あとで担当になったときに通知が止まるため）
- 30 日より古い行は[定期処理](#定期処理タスクスケジューラ)が消す

### 通知のメール（`notices.mail`）

自分に関わる通知を、QGIS を閉じている人にも、社内の Exchange から SMTP で送る（2026-12-28、tsudo「Exchangeは社内設置だね」）。送るのは[定期処理](#定期処理タスクスケジューラ)を登録した 1 台だけで、利用者の MIKAGE は送らない。設定ファイルに書くまで何も送らない。

```jsonc
"notices": {
  "url": "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/78",
  "mail": {
    "server": "mail.example.local",            // Exchange サーバーの名前。必須
    "from": "mikage@example.local",            // 差出人。必須
    "address": "{user}@example.local",         // 宛先の形。TBL_USERS の EMAIL がある人は、そちら
    "groupAddress": "mikage-dev@example.local", // 開発者グループの配布リスト
    "titleLevel": "社外秘"                      // この機密区分までのチケットだけ、題名を書く
    // "kinds": ["TICKET_CREATE", "TICKET_ASSIGN"]  // これだけをメールする。省略はすべて
  }
}
```

| キー | 内容 | 省略したとき |
| --- | --- | --- |
| `server`・`port` | サーバーの名前とポート | `port` は 25 |
| `startTls` | STARTTLS で暗号化する。社内の認証局の証明書は、ツールの `--ca-file` で渡す | false |
| `from` | 差出人のアドレス。返信は届かない前提の、送信専用のアドレスがよい | 省略不可 |
| `address` | `{user}` にユーザー名（`TBL_USERS`・`TBL_REQUEST_GROUP` の名前。`ドメイン\名前` なら名前だけ）が入る | `EMAIL` のある人だけに送る |
| `groupAddress` | 開発者グループあての通知の宛先。グループの名簿は読まない | グループあてはメールしない |
| `titleLevel` | 題名（と自動化の名前）を書いてよい、いちばん高い[機密区分](#機密区分)。`classification.levels` の名前か符号 | 題名を書かない |
| `kinds` | メールする通知の種類（下の表の `NOTICE_KIND`）の配列 | すべて |

| `NOTICE_KIND` | できごと | 宛先 |
| --- | --- | --- |
| `TICKET_CREATE`・`TICKET_RULE` | 新しいチケット・自動化の「知らせる」 | [上の表](#汎用通知notices) |
| `TICKET_ASSIGN` | 担当に指定された | 新しい担当 |
| `TICKET_MENTION`・`TICKET_COMMENT` | コメントで名前を指定された・返信が付いた | 指定された人・報告した人と担当とウォッチしている人 |
| `TICKET_DONE` | 完了になった | 報告した人・担当・ウォッチしている人 |
| `TICKET_APPROVAL` | 承認を申請された・承認された・差し戻された | 承認する人・報告した人と担当とウォッチしている人 |
| `TICKET_DUE` | 期限まで 1 日以内になった（期限ごとに 1 回） | 担当 |
| `REQUEST_APPROVAL` | 撮像依頼の申請・出し直し・取り下げと、調整・承認・差し戻し・却下（[承認制](requests.md)、`requestStores[].approvals`） | チームのまとめ役・申請した人 |

- `TICKET_ASSIGN` から下は、`mail` があるときだけ、定期処理がチケットと承認の記録から見つけて `TBL_NOTICE` に書く（`mikage/core/notice_post.py`）。人の保存は待たせない。同じ出来事は 1 回だけで、あとで変わったもの（担当を付け替えた、申請がもう承認されたなど）は送らない
- 画面の通知（「通知」ドックのタブ「チケット」「依頼」・ブラウザ）は、これまでどおりチケットと承認の記録から作る。定期処理やメールが止まっていても届く

- 本文は、できごと・チケットの番号・プロジェクト・開くアドレス（`http://127.0.0.1:47632/#tickets/TKT-000128`。ミカゲを起動している PC で開ける）。返信の中身や差し戻しの理由は書かない。撮像依頼は、依頼の ID・チームと、`TBL_IMAGING_REQUEST` の区分が `titleLevel` までなら名称。題名を書いたメールには、件名と本文の頭に機密区分の印を付ける。チケットの表に区分がなく、チケットにも区分がないときは、題名を書かない
- チームの人は `TBL_REQUEST_GROUP` から。ポータルのグループにつないだチームは、そのグループの名簿を読む（定期処理のアカウントがグループのメンバーかポータルの管理者のとき。読めなければ、そのチームには送らず、ログに出す）。まとめ役のグループも同じ
- 1 つの出来事は 1 通。人とチームの両方で宛先になった人にも 1 通だけ。した本人と、チケットを見られない人には送らない（見られる人を絞ったプロジェクトでは、管理者・進める人・報告した人・担当・ウォッチしている人だけ）
- 送る前に `MAILED_AT` を書き、サーバーにつながらなければ空に戻して次の回に送る。表に書けないときは送らない（同じメールを何度も送らないため）
- 24 時間より前の出来事は送らない（ツールが長く止まっていたあとに、古い通知をまとめて送らないため）。`mail` を初めて書いたときは、直前 24 時間の分が届く。1 回に 200 通まで
- サインインはしない。Exchange の標準の受信コネクタ（Default Frontend、ポート 25）は、社内のドメインあてなら認証なしで受け付ける。`550 5.7.54 Unable to relay` で断られるときは、宛先が社内のドメインか、Exchange の管理者に確かめる。設定ファイルは全員が読むので、パスワードを書く項目はない
- 自動返信（不在通知など）が返らないように、`Auto-Submitted` と `X-Auto-Response-Suppress` を付ける

**始め方**:

1. Exchange の管理者に確かめる: サーバーの名前、定期処理の PC から 25 番ポートで社内あてに送ってよいか、暗号化が要るか、差出人のアドレス、開発者グループの配布リスト、題名を書いてよい機密区分
2. 設定ファイルの `notices` に `mail` を足して公開する
3. 定期処理の PC で確認のメールを 1 通だけ送る（ほかの処理はしない）:

   ```bat
   "C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat" "%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\mikage\scheduled_tickets.py" --config "\\fileserver\gis\mikage\config.json" --mail-test 自分のアドレス
   ```

4. 届いたら、あとは次の回から送る。ログに「通知のメール 3 件」と、宛先のない人・サーバーが断った理由が出る

## 核（`mikage/core/tickets/`）

`tables.py`（設定と表の属性）・`templates.py`（プロジェクトのテンプレート）・`store.py`（表の読み書き）・`people.py`（利用者とチーム）・`rules.py`（権限・進める順番・目標の時間・承認・自動化・繰り返しの計算。Esri なしでテスト）・`service.py`（窓口とドックが使う `TicketDesk`）・`notices.py`・`report.py`・`clockwork.py`（定期処理の 1 回分 `TicketDesk.tick`。窓口にはない）・`facts.py`（つないだデータの動き）・`mikage/core/ticket_draft.py`（[文章から仮入力](#文章から仮入力)。生成 AI は `mikage/qgis_io/ticket_draft_io.py`）・`mail.py`（メールするチケットの通知。送り方は `mikage/core/notice_mail.py`・`notice_post.py`、撮像依頼は `mikage/core/request/approval_mail.py`）・`ticket_job.py`（定期処理のツール）・`machine.py`（MIKAGE が自分で作るチケットとコメント。[稼働の確認](uptime.md#停止のチケット)の停止）・`api.py`（ほかから使う入口）。QGIS には依存しない。

- ドックだけが使うもの: `TicketDesk.mine({"project"})` → `{rows, at}`（自分が報告したものと「自分も同じ」を押したもの。完了も含め新しい順に 200 件）。`attach` の `bytes` に中身をそのまま渡せる
- 「自分も同じ」を押した人は、そのチケットを読めて、ウォッチしている人と同じ通知が届く
- 添付の送り方と読み方は `Files`（`post`・`get`）で渡す。QGIS では `mikage/qgis_io/row_files.py`、QGIS なしでは `analysis_server.PlainRowFiles`
- `/mikage/input/tickets/attach` だけ、要求の本文を 14 MB まで受ける（ほかは 4 MB）
