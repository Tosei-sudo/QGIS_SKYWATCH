# 文章の手伝いのモデル

「文章の手伝い」（設定の `textAssist`）で使う小さな生成 AI のモデル。説明の「[文章の手伝い](../docs/features/observations.md#文章の手伝い小さな生成-aitextassist)」の手順で、2026-11-20 に作って確かめたもの。

| フォルダー | 元のモデル | 大きさ |
|---|---|---|
| `sarashina-1b-int4/` | [sbintuitions/sarashina2.2-1b-instruct-v0.1](https://huggingface.co/sbintuitions/sarashina2.2-1b-instruct-v0.1)（MIT） | 0.85 GB（11 ファイル） |
| `sarashina-3b-int4/` | [sbintuitions/sarashina2.2-3b-instruct-v0.1](https://huggingface.co/sbintuitions/sarashina2.2-3b-instruct-v0.1)（MIT） | 2.0 GB（15 ファイル） |

重み（`model.onnx.data`, `model.onnx.data2` …）と `tokenizer.json` は Git LFS に置いてある。普通に clone しただけでは落ちてこない（`.lfsconfig` の `fetchexclude`。中身の代わりに 130 バイトほどの目印のファイルになる）。プラグインの zip にも入らない。

## 取り方

[Git LFS](https://git-lfs.com/) を入れて（Git for Windows には入っている）、clone したフォルダーで:

```
git lfs install
git lfs pull -I "models/sarashina-3b-int4/**" -X ""
```

- 1B だけなら `models/sarashina-1b-int4/**`、両方なら `-I` を省いて `git lfs pull -X ""`
- `-X ""` は `.lfsconfig` の「models を落とさない」を外すためのもの。`-I` だけでは何も落ちてこない
- GitHub の無料枠では LFS のダウンロードはリポジトリ全体で月 10 GB まで（3B で 2.0 GB、両方で 2.9 GB 使う）。一度取ったら社内の共有フォルダーに置いて、そこから配る
- GitHub の画面で 1 ファイルずつ「Download raw file」しても取れる（同じく枠を使う）

## 使い方

取ったフォルダーをそのまま（ファイルを全部、同じフォルダーに）共有フォルダーか社内の Web サーバー（zip にして）に置き、設定ファイルに書く:

```jsonc
"textAssist": {
  "models": {
    "small": "\\\\fileserver\\gis\\models\\sarashina-1b-int4",
    "large": { "path": "\\\\fileserver\\gis\\models\\sarashina-3b-int4", "threads": 4 }
  },
  "tasks": { "tidyNote": "large", "handoverDraft": "large", "noteFields": "large",
             "searchWords": "large", "summary": "large", "translate": "large", "requestDraft": "large" }
}
```

使う人がそれぞれ「担当と個人設定…」の「生成 AI の機能」を入れると、ボタンが出る（初めは出ない）。軽い PC では `tidyNote`・`noteFields`・`searchWords` を `small` に。速さと出来の実測は README の表のとおり。

## 作り直すとき

README の手順で変換したあと、`python scripts/split_model_data.py <変換したフォルダー> <出力フォルダー> 280` で重みを 280 MB 以下のファイルに分けてからここに置く（GitHub LFS は 1 ファイル 2 GB まで、共有ファイルも大きいファイルは送れないため）。古いモデルを消しても LFS の容量は戻らない（無料枠は 10 GB）。

## GPU で動かす（DirectML、2026-11-29）

Windows 版の zip の ONNX Runtime GenAI（Windows ML 版）は、DirectML で GPU を使える（DirectX 12 対応の NVIDIA・AMD・Intel）。ただしモデルは GPU 用に変換し直したものが要る（上の int4 は CPU 用の作り）。設定に CPU 用と並べて書くと、ミカゲは GPU 用を先に読み、次のときは CPU 用で動く:

- GPU 用を読めない（DirectX 12 の GPU がない・GPU のメモリーが足りない・CPU の組の zip・フォルダーがない）
- GPU で書いている途中で失敗した（ドライバーのリセットなど）。このときは同じ答えを CPU でもう一度書く。読み込んだままのあいだは CPU 用を使い（CPU での書き直しを取り消したときも）、`keepMinutes` が過ぎていったん手放したあとは、また GPU 用から試す

変換の手順:

1. 道具は CPU 用と同じ（[文章の手伝い](../docs/features/observations.md#文章の手伝い小さな生成-aitextassist)の手順 1・2）。GenAI は zip に入っているのと同じ 0.20 にそろえる（`python -m pip install onnxruntime-genai==0.20.0 …`）。変換する PC に GPU は要らない
2. 変換は `-e dml`: `python -m onnxruntime_genai.models.builder -i sarashina2.2-3b -o sarashina-3b-dml -p int4 -e dml`。重みは int4 のまま、計算は fp16 になる。CPU 用で付けた `--extra_options op_types_to_quantize=MatMul/Gather` は、DirectML で動くか確かめていないので付けない
3. できた `genai_config.json` の `provider_options` に `"dml"` があることを確かめる（`-e cpu` で作ったものにはない）
4. CPU 用と同じように置いて、そのモデルに `gpu` を書き足す:

```jsonc
"textAssist": {
  "models": {
    "large": { "path": "\\\\fileserver\\gis\\models\\sarashina-3b-int4",
               "gpu":  "\\\\fileserver\\gis\\models\\sarashina-3b-dml" }
  },
  "tasks": { "tidyNote": "large", "summary": "large" }
}
```

5. どちらで動いたかは、QGIS のログの「MIKAGE」タブに出る。GPU 用のときは「文章の手伝いのモデル large は GPU 用で実行」、CPU に戻ったときは「…は GPU 用を読めなかったので CPU 用で実行（理由）」か「…は GPU で書けなかったので CPU 用で実行（理由）」。タスク マネージャーの「パフォーマンス ▸ GPU」で専用 GPU メモリーが増えていれば GPU で動いている

確かめていないこと（この開発環境には GPU がない）: GPU で実際に速くなるか、使う GPU のメモリー、CPU 用と答えが変わらないか。1B・3B も、「ミカゲと話す」向けの中国系でない 8〜12B（Ministral 3 8B・Gemma 4 12B。builder が読める種類）も、PC で比べてから使う。Qwen3.5 は線形注意の層があり、DirectML で動くかわからない。

**gpt-oss-20b は DirectML では動かせない**: builder は DirectML では MoE の専門家（重みの 9 割）を int4 で持てず（int4 の MoE は CPU・CUDA・WebGPU だけ）、fp16 に広げて書く。できるモデルは約 40 GB で、PC の GPU には載らない。gpt-oss-20b を GPU で動かすなら、下の「[gpt-oss-20b を使うとき](#gpt-oss-20b-を使うとき)」の llama.cpp のサーバーを、社内の GPU サーバーか、その PC で動かす。

## 部品の提案のモデル（3〜4B 級）

統合データ分析のダッシュボードの「どう見せたい？」（`textAssist.tasks.dashboardPart`、[説明](../docs/features/analysis.md#どう見せたいdashboardpart)）は、部品・データ・列の一覧から選ぶだけなので 3〜4B 級で足りる。上の sarashina 3B では外れが多い（72 の頼みで 26）。大きいのでここには置かない。

| モデル | 大きさ | 使うメモリー | 当たり |
|---|---|---|---|
| [Gemma 4 E4B](https://huggingface.co/google/gemma-4-E4B-it)（Google、Apache 2.0）おすすめ | 5.6 GB | 約 6 GB | 部品 66/71、中身 20/24（変換したものを本番のコードで） |
| [Ministral 3 3B](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512)（Mistral AI、Apache 2.0）軽くするなら | 2.1 GB | 約 5 GB | 部品 65/72、中身 19/24（検討のときの問い方。llama.cpp） |

**Gemma 4 E4B の作り方**（2026-12-23、Linux の CPU で確かめた。Windows では未確認）。ONNX Runtime GenAI 0.20 の builder は E4B を変換できないので、onnx-community の ONNX（Transformers.js 用）を 1 つのモデルにまとめる:

1. `python -m pip install onnx numpy huggingface_hub`
2. 元を落とす（約 5.6 GB）: `python -c "from huggingface_hub import snapshot_download as d; d('onnx-community/gemma-4-E4B-it-ONNX', local_dir='gemma-4-e4b-onnx', allow_patterns=['*.json', '*.jinja', 'onnx/embed_tokens_q4.onnx*', 'onnx/decoder_model_merged_q4.onnx*'])"`
3. `python scripts/make_gemma_e4b.py gemma-4-e4b-onnx gemma-4-e4b-int4`
4. できたフォルダーを共有フォルダーに置いて `"e4b": "\\\\fileserver\\gis\\models\\gemma-4-e4b-int4"`、タスクに `"dashboardPart": "e4b"`

社内サーバー（llama.cpp・vLLM など OpenAI 互換）でも動く。このときは `{ "url", "model" }` で書き、答えは JSON の形（`response_format`）で一覧の名前に絞らせる。候補の名前を毎回送るので、CPU だけのサーバーでは部品 1 つに 15 秒ほどかかる（この PC で動かすより遅い）。GPU のあるサーバー向け。本番のコードで Ministral 3 3B に抜き取りで聞くと、部品は 9 問とも、中身は 8 問中 5 問が正しい。Ministral 3 3B は GGUF（Q4）を llama.cpp で動かして確かめた。ONNX への変換は未確認なので、使うならサーバーで。

## 「ミカゲと話す」のモデル（9B 級）

「ミカゲと話す」（`textAssist.tasks.chat`。2026-11-28 までの「データに質問」の `dataChat` と「文で操作」の `command` をまとめた）は表の質問を SQL にするので、上の 3B では足りない（検討の 30 問で 3B は 2 問、Qwen3.5-9B は 24〜26 問が正しい SQL。操作の頼みは 32 文のうち 31 文。[ミカゲと話す](../docs/features/analysis.md#ミカゲと話すchat)）。9B は 5.7 GB と大きく、LFS の枠に入らないのでここには置かない。どちらかで用意する:

- **PC で動かす**: [Qwen/Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B)（Apache 2.0）を上の手順と同じく ONNX Runtime GenAI（0.20 以降。builder が `Qwen3_5` を読める）で int4 に変換し、共有フォルダーに置いて `"qwen9b": "\\\\fileserver\\gis\\models\\qwen3.5-9b-int4"`。メモリ 8 GB 程度、初めの 1 問は 1〜2 分、あとは 1 問 10〜20 秒
- **社内の GPU サーバー**: vLLM・llama.cpp の server など OpenAI 互換のサーバーで Qwen3.8-27B などを動かし、`"qwen9b": { "url": "https://llm.example.local/v1", "model": "qwen3.8-27b", "timeoutSeconds": 300 }`（QGIS の認証設定とプロキシを使う）

```jsonc
"textAssist": {
  "models": { "large": "\\\\fileserver\\gis\\models\\sarashina-3b-int4",
              "qwen9b": "\\\\fileserver\\gis\\models\\qwen3.5-9b-int4" },
  "tasks": { "requestDraft": "large", "chat": "qwen9b" }
}
```

サーバーができたら `models.qwen9b` を URL に変えるだけで切り替わる。

### gpt-oss-20b を使うとき

[openai/gpt-oss-20b](https://huggingface.co/openai/gpt-oss-20b)（OpenAI、Apache 2.0。21B のうち 1 語ごとに働くのは 3.6B の MoE）は、中国系でないモデルのうち 30 問の SQL が Qwen3.5-9B にいちばん近い（26 問。Qwen3.5-9B は 24〜26 問）。働く重みが少ないので 1 問 7〜8 秒と速い（2026-11-28 の検討、llama.cpp・CPU 4 コア。初めの 1 問は指示文の読み込みで 1 分ほど）。代わりにファイルが 12〜13 GB と大きく、メモリを 14 GB ほど使う。

gpt-oss は答える前に考える（Harmony という書き方で、考えを analysis に、答えを final に書く）。ミカゲは考えを飛ばして final から書かせる（検討では考えさせても正しい SQL は増えなかった）。設定に書き足すことはない。PC ではモデルのフォルダーが gpt-oss のもの（`genai_config.json` の種類が `gptoss` か、チャットの型に `<|channel|>` がある）なら、サーバーでは `model` の名前に `gpt-oss` が入っていれば、そう扱う。

- **PC で動かす**（メモリ 32 GB 以上）:
  1. 元のモデルを落とす（約 13 GB。`original/` と `metal/` は要らない）: `python -c "from huggingface_hub import snapshot_download as d; d('openai/gpt-oss-20b', local_dir='gpt-oss-20b', ignore_patterns=['original/*', 'metal/*'])"`
  2. 変換: `python -m onnxruntime_genai.models.builder -i gpt-oss-20b -o gpt-oss-20b-int4 -p int4 -e cpu`（ONNX Runtime GenAI 0.20 以降。builder が `GptOssForCausalLM` を読める。できるのは 13 GB ほど）
  3. 共有フォルダーに置いて `"gptoss": "\\\\fileserver\\gis\\models\\gpt-oss-20b-int4"`。初めて使うとき PC のプロファイルに写すので、PC の空きも 13 GB ほど要る
- **その PC の GPU で動かす**（2026-11-29）: llama.cpp の `llama-server`（[リリース](https://github.com/ggml-org/llama.cpp/releases)の Windows 版。どの GPU でも動く Vulkan 版か、NVIDIA なら CUDA 版）をその PC で動かし、ミカゲからはサーバーとして使う。ミカゲの変更は要らない
  1. `llama-server -m gpt-oss-20b-mxfp4.gguf --jinja -c 8192 -ngl 99 --host 127.0.0.1 --port 8080`（[ggml-org/gpt-oss-20b-GGUF](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF)、12 GB）。GPU のメモリーが 16 GB より少なければ `--n-cpu-moe 12` などを足す（その数の層の専門家を PC のメモリーに置く。GPU に載り切るまで数を増やす）
  2. 設定は `"gptoss": { "url": "http://127.0.0.1:8080/v1", "model": "gpt-oss-20b" }`。QGIS にプロキシを設定しているなら、プロキシを使わない宛先に `127.0.0.1` を足す
  3. サーバーは QGIS より先に動かしておく（Windows のスタートアップやタスク スケジューラーで。止まっていると E611）
- **社内の GPU サーバー**（GPU メモリ 16 GB 以上）: `llama-server -m gpt-oss-20b-mxfp4.gguf --jinja -c 8192`（[ggml-org/gpt-oss-20b-GGUF](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF)）なら `"gptoss": { "url": "https://llm.example.local/v1", "model": "gpt-oss-20b", "timeoutSeconds": 300 }`、`vllm serve openai/gpt-oss-20b` なら `"model": "openai/gpt-oss-20b"`。ミカゲは考えを短く（`reasoning_effort: low`）頼み、考える分として書く長さに 1024 トークンを足す。考えはサーバーが答えと分けて返す（llama.cpp の `reasoning_content`、vLLM の reasoning）ので、答えだけを読む（分けずに返すサーバーでも final だけを拾う）

```jsonc
"textAssist": {
  "models": { "gptoss": "\\\\fileserver\\gis\\models\\gpt-oss-20b-int4" },
  "tasks": { "chat": "gptoss" }
}
```
