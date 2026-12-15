# 観測記録の取り込み: Python から呼ぶ（関数 `import_observations`）

外部の判読システムの結果を変換するスクリプトを Python で書くとき、規定形式（[README.md](README.md)）の JSON をファイルに置かずに、関数で MIKAGE の観測記録へ流し込める（2026-12-04 追加。tsudo「この関数の呼び出し方法を詳し目に教えて」「リポジトリにもDOCSに入れといてほしい」）。動く例は [`example_from_csv.py`](example_from_csv.py)（CSV → 規定形式 → 取り込み）と [`example.csv`](example.csv)。

関数がすることは、コマンド `import_observations.py --file` と同じ（点検・記録 ID・送り直しの上書き・対象物の続き・分類・出どころ。決まりは [README.md の「取り込みの決まり」](README.md#取り込みの決まり)）。

## 1. 動かす Python と読み込み方

- **Python**: QGIS の Python がいちばん確実（`C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat`、または OSGeo4W Shell の `python`）。QGIS は起動しない。ほかの Python を使うなら NumPy が要る（MIKAGE の部品が読み込む）。確かめているのは QGIS 3.34 の Python（3.12）
- **読み込み**: `sys.path` に MIKAGE のプラグインのフォルダ（`mikage`）の**親**を入れてから読み込む。プラグインを入れた PC なら `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins`。プラグインを入れていない PC（変換用のサーバーなど）では、`mikage` フォルダをどこかに置いてその親を入れる

```python
import os, sys
sys.path.insert(0, os.path.expandvars(r"%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins"))

from mikage.import_observations import import_observations
from mikage.core.job_tools import UsageError        # 設定や引数の誤りのときの例外
```

`mikage` フォルダそのものを `sys.path` に入れると読み込めない（中のフォルダがばらばらのモジュールとして見えるため）。

## 2. いちばん短い呼び出し

```python
data = {
    "format": "mikage-observations",
    "version": 1,
    "system": "判読システムA",
    "records": [
        {"id": "A-20261203-0001", "time": "2026-12-03T09:12:00+09:00",
         "lon": 139.6512, "lat": 35.2931, "kind": "船舶 > 艦艇 > 護衛艦", "name": "かが"},
    ],
}
result = import_observations(data, r"\\fileserver\gis\mikage\config.json")
print(result.text())    # 新規 1
```

同じ `data` をもう一度渡しても、記録は増えない（2 回目は「変更なし」）。

## 3. 引数

```python
import_observations(data, config="", save=True, *, store="", user="", password="", credential="",
                    editor="", ca_file="", name="", client=None)
```

| 引数 | 既定 | 中身 |
| --- | --- | --- |
| `data` | （必須） | 取り込むもの。規定形式の**辞書**、その **JSON の文字列**（`bytes` も可、UTF-8）、または **JSON ファイルのパス**（`str` か `pathlib.Path`） |
| `config` | `""` | MIKAGE の設定ファイル。パスか `http(s)://` の URL。`""` ならプラグインのフォルダの `config.json`。読み込み済みの設定（`PluginConfig`）も渡せる |
| `save` | `True` | `False` は**試行**（書かずに判定だけ。→ [7](#7-試行savefalse)） |
| `store` | `""` | 保存先（設定ファイルの `observationStores` の `label`）。`""` なら最初の保存先 |
| `user`・`password` | `""` | サインインのユーザー名とパスワード（ArcGIS の `generateToken`）。→ [4](#4-サインイン) |
| `credential` | `""` | Windows の資格情報マネージャーの名前（`user`・`password` の代わり）。→ [4](#4-サインイン) |
| `editor` | `""` | 作成者・更新者の 4 列（[`editTracking`](../admin/operations.md#作成者更新者の記録edittracking)）に書く名前。`""` なら実行するアカウント（`USERNAME`） |
| `ca_file` | `""` | サーバーの証明書を確かめる CA の PEM ファイル（社内 CA のとき） |
| `name` | `""` | 結果（`result.file`）と監査ログに出る名前。`data` がパスならそのファイル名 |
| `client` | `None` | 使う `EsriClient`（テスト用。渡すとサインインはその `EsriClient` のもの） |

`system`・`records` などデータの中身は [README.md の「形」](README.md#形) のとおり。記録の `time` は**時差まで**書く（`2026-12-03T09:12:00+09:00`）。時差のない日時はその記録だけエラーになる（例の `to_time` が直し方）。

## 4. サインイン

上から最初に当たるものを使う。

| 渡すもの | サインイン |
| --- | --- |
| `user` と `password` | そのユーザーの ArcGIS のトークン |
| `credential` | Windows の資格情報マネージャーの「汎用資格情報」のユーザーとパスワードでトークン。実行するアカウントで先に `cmdkey /generic:MIKAGE-import /user:svc_mikage /pass` と登録し、`credential="MIKAGE-import"`（Windows のみ） |
| `user` だけ | パスワードは環境変数 `MIKAGE_PASSWORD`（なければ `UsageError`） |
| どれも渡さない | 設定ファイルの `signIn` だけ（統合 Windows 認証なら、実行するアカウントで入る） |

パスワードをスクリプトに書かないで済むよう、`credential` か `signIn`（統合 Windows 認証）を勧める。SAML の `signIn` はこの関数では使えない（`user`・`credential` のトークンなら使える）。定期照合のコマンドと同じ仕組み（[定期照合（タスクスケジューラ）](../features/requests.md#定期照合タスクスケジューラ)）。

## 5. 戻り値（`ImportResult`）

| 属性 | 中身 |
| --- | --- |
| `result.ok` | `True`: すべて入った（「変更なし」「人が変更」「削除済み」を含む）。エラーの記録も全体の問題もなく、止まっていない |
| `result.text()` | 1 行の要約（`新規 3・更新 1・変更なし 2・エラー 1（4 件目 A-4: 分類体系にない種別「…」）`。試行なら頭に `試行: `） |
| `result.as_json()` | 結果ファイル（`〈名前〉.result.json`）と同じ中身の辞書（[README.md の「結果ファイル」](README.md#結果ファイル名前resultjson)）。保存・ログに使うならこれ |
| `result.as_json()["counts"]` | 件数（`new`・`updated`・`unchanged`・`changedByPerson`・`deleted`・`error`） |
| `result.errors` | エラーの記録の件数 |
| `result.problems` | ファイル全体を取り込めなかった理由（形が違う・保存先を読めない）。空でなければ何も書いていない |
| `result.stopped` | `True`: サーバーに届かず途中で止まった（→ [6](#6-うまくいかないとき)） |
| `result.notes` | 全体の注意（建物台帳を読めない・保存先に出どころの列がない） |
| `result.outcomes` | 記録ごとの結果（`records` の順） |

`result.outcomes` の 1 件（`o`）:

| 属性 | 中身 |
| --- | --- |
| `o.index` | `records` の中の位置（**0 から**。人に見せるときは `o.index + 1` 件目） |
| `o.id` | 送った `id` |
| `o.action` | `新規`・`更新`・`変更なし`・`人が変更`・`削除済み`・`エラー` |
| `o.reason` | エラー・人が変更・削除済みの理由 |
| `o.warnings` | 入ったが気をつけること |
| `o.changed` | 「更新」で変わった項目 |
| `o.record` | 書いた記録（新規・更新）か、既にある記録。`o.record.id` が MIKAGE の記録 ID（`OBS_ID`）、`o.record.object_id` が対象物 ID（`OBJ-…`）。エラーなら `None` |

```python
for o in result.outcomes:
    print(o.index + 1, o.id, o.action, o.reason)
    if o.record is not None:
        print("   ", o.record.id, o.record.object_id)
```

外部システムに MIKAGE の記録 ID を返したいときは `o.record.id` を使う。記録 ID は `system` と `id` から毎回同じものに決まるので、送り直しても変わらない。

## 6. うまくいかないとき

| こと | 関数は | すること |
| --- | --- | --- |
| 設定ファイルがない・読めない、`store` の保存先がない、`user` のパスワードがない | `UsageError` を出す（何も書かない） | 引数か設定を直して呼び直す |
| データの形が違う（`system` がない、`records` が空、全体に知らないキー） | `result.problems` に理由。何も書かない | 変換を直して送る |
| 1 件の記録の誤り（分類にない種別、時差のない日時、範囲外の経度、記録に知らないキー） | その記録だけ「エラー」（`o.reason`）。ほかは入る | 直して、**ファイル全体を送り直してよい**（入った記録は「変更なし」） |
| サーバーに届かない・途中で止まった | `result.stopped` が `True`（理由は `problems` か、入らなかった記録の `o.reason`）。例外は出さない | しばらくして**同じデータ**を送り直す（入った分は「変更なし」、残りが入る） |
| MIKAGE で人が直した記録・削除した記録 | 上書きせず「人が変更」「削除済み」。`ok` は `True` のまま | 外部の値を入れたいなら MIKAGE で直す |

送り直しで、書かなかった任意の項目は**空で上書き**される（[README.md](README.md#形)）。前の回と同じ項目を毎回すべて書く。

## 7. 試行（`save=False`）

保存先と分類体系を読んで判定だけし、何も書かない（監査ログにも残らない）。分類の対応表を作るとき、初めて流すとき、送る前に件数を確かめるときに使う。

```python
result = import_observations(data, config, save=False)
print(result.text())    # 試行: 新規 120・エラー 3（…）
```

## 8. ログと監査ログ

- **ログ**: 設定ファイルの問題とサインインの注意を、Python の `logging`（`mikage.import_observations` など）に INFO で出す。画面に出すには `logging.basicConfig(level=logging.INFO, format="%(message)s")`
- **監査ログ**: 書いた件数を監査ログ（設定ファイルの `auditLog`）に残す。控えは `%LOCALAPPDATA%\MIKAGE\import_observations`（コマンドと同じ）。QGIS の Python コンソールから呼ぶと、プラグインの監査ログに入る
- **記録の中**: 出どころ（`SOURCE`）は「外部判読」、`AI_LAYER` に `system`、`AI_RESULT_ID` に `id`。記録者（`OBSERVER`）は `recordedBy`、なければ `system`

## 9. 気をつけること

- **`system` は決めたら変えない**。記録 ID と対象物 ID は `system` と `id`・`thing` から決まるので、変えると別のシステムの記録として入り直す
- **`id` は外部システムの中で一意で、変わらないもの**にする（同じ観測を送り直すと上書きになるのはこの `id` が同じとき）
- **1 回に 10,000 件まで**。多いときは同じ `system` のまま分けて呼ぶ。呼ぶたびにサインインと分類体系の読み込みをするので、1 件ずつより、まとめて呼ぶほうが速い
- **1 回に 1 システム**。システムが違えば別に呼ぶ
- **分類**は保存先の分類体系にあるものだけ（`kind` のパスか `classId`）。外部の種別との対応表は変換側で持つ（例の `KIND_OF`）
- 関数は**ロックを取らない**（多重起動しないのはコマンドだけ）。同じシステムのデータを、関数とコマンド（`--inbox`）の両方から同時に流さない

## 10. 例: CSV から（`example_from_csv.py`）

[`example_from_csv.py`](example_from_csv.py) は、[`example.csv`](example.csv) のような CSV を読み、規定形式に直して取り込む。頭の 4 つの定数と `to_data` の列名を外部システムに合わせて書き換えて使う。

| 定数 | 中身 |
| --- | --- |
| `PLUGINS` | `mikage` フォルダの親 |
| `CONFIG` | MIKAGE の設定ファイル |
| `SYSTEM` | 外部システムの名前（変えない） |
| `KIND_OF` | 外部の種別 → MIKAGE の分類のパス |

```bat
rem 試行（書かずに判定だけ）
"C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat" example_from_csv.py example.csv --dry-run
rem 取り込む。--json で、作った規定形式の JSON も書き出して確かめられる
"C:\Program Files\QGIS 3.34.12\bin\python-qgis-ltr.bat" example_from_csv.py example.csv --json example.json
```

していること:

1. CSV を UTF-8（BOM 可）で読む
2. 種別を `KIND_OF` で MIKAGE の分類のパスに直す。対応のない行は送らずに知らせる（送っても「分類体系にない種別」のエラーで返る）
3. 日時を時差つきにする（`2026/12/03 09:12:00` は日本時間として `2026-12-03T09:12:00+09:00`）
4. 値のある任意の項目だけを書く（艦名 → `name`、追跡 ID → `thing`、全長 → `length`、画像 ID・衛星 → `image`）
5. `import_observations` を呼び、要約と記録ごとの理由を出す。終了コードは 0 すべて入った、1 エラーの記録か対応のない行があった、2 取り込めなかった（後で送り直す）

`example.csv` の 4 行目（種別 `SUB`）は、対応がなくて送らない行の例。

タスクスケジューラで定期的に回すなら、例のスクリプトを登録するか、変換で JSON ファイルを受け口に書き、取り込みはコマンド `import_observations.py --inbox` に任せる（[README.md の「コマンド」](README.md#コマンドタスクスケジューラ)。済んだファイル・結果のファイルが残るので後から追いやすい）。

## 例が動くこと

`mikage/tests/test_observation_import.py` が、`example_from_csv.py` で `example.csv` を規定形式に直し、関数で取り込めること（試行・保存・送り直し）を確かめる。
