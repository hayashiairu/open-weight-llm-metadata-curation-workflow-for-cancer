<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="05_run_step6_8.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 05_run_step6_8_ja.md

## 目的
- 既存の取得済みデータに対して Step6/7/8 を再実行する手順をまとめる。

## 前提
- 既に `out/<timestamp>/...` に取得済みデータがあること
- `WF_OUT_BASE` / `WF_SHARED_BASE` / `WF_MODEL_NAME` を必要に応じて指定

## Step6: 既存データで分類を再実行
```bash
# モデルを変えて分類タスクの実行（ローカルモデル, LM Studioで準備して実行）
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
python steps/step6_classify.py

# 備考: ローカルモデル利用時は `WF_MODEL_NAME` を省略して構いません。
# `config.yaml` の `llm.models` 先頭（または `llm.model` の値）が既定で選ばれます。
# 特定のローカルモデルを明示したい場合だけ `export WF_MODEL_NAME="<model_name>"` を付けてください。

# モデルを変えて分類タスクの実行、クローズドモデル（OpenAI, config.yamlにモデル名と設定を保存）
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
export WF_MODEL_NAME="gpt-4o-mini-2024-07-18"
python steps/step6_classify.py

# モデルを変えて分類タスクの実行、クローズドモデル（Gemini, config.yamlにモデル名と設定を保存）
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
export WF_MODEL_NAME="gemini-3-pro-preview"
python steps/step6_classify.py

# モデルを変えてマークダウン作成の実行
export WF_OUT_BASE="$(pwd)/out/20251207_004210/qwen3-30b-a3b-instruct-2507"
export WF_MODEL_NAME="qwen3-30b-a3b-instruct-2507"
python steps/step8_generate_markdown_summary.py
```

```bash
# モデルを変えて分類タスクの実行（{timestamp} は出力ディレクトリのタイムスタンプ）
export WF_OUT_BASE="$(pwd)/out/{timestamp}"
python steps/step6_classify.py

# モデルを変えてマークダウン作成の実行（{effective_slug} は Step6 が検出した実モデル名スラグ）
export WF_OUT_BASE="$(pwd)/out/{timestamp}/{effective_slug}"
export WF_MODEL_NAME="{effective_slug}"
python steps/step8_generate_markdown_summary.py
```

## Step6: 失敗したプロジェクトだけ再実行
```bash
### GPT
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gpt-3_5-turbo-0125"
python steps/step6_classify.py --ids-file out/20251207_004210/gpt-3_5-turbo-0125/logs/step6_failed_ids.txt

### Gemini
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gemini-2_5-flash"
python steps/step6_classify.py --ids-file out/20251207_004210/gemini-2_5-flash/logs/step6_failed_ids.txt
```

## Step7/8: モデル出力から Markdown を再生成
### 例1: クローズドモデル（gemini-2.5-pro）で再生成
```bash
# 1) 出力先を指定（対象モデルのディレクトリと共有ディレクトリ）
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gemini-2_5-pro"
export WF_SHARED_BASE="$(pwd)/out/20251207_004210/shared"
export WF_MODEL_NAME="gemini-2.5-pro"

# 2) カテゴリID抽出＋YAMLコピー（Step7）
python steps/step7_extract_category_ids.py

# 3) Markdown生成（Step8）
python steps/step8_generate_markdown_summary.py
```

### 例2: ローカルモデル（例: qwen3-30b-a3b-instruct-2507）で再生成
```bash
export WF_OUT_BASE="$(pwd)/out/20251207_004210/qwen3-30b-a3b-instruct-2507"
export WF_SHARED_BASE="$(pwd)/out/20251207_004210/shared"
export WF_MODEL_NAME="qwen3-30b-a3b-instruct-2507"

python steps/step7_extract_category_ids.py
python steps/step8_generate_markdown_summary.py
```

## run_all で Step6/Step8 のモデルを個別指定
```bash
# Step6 だけ指定（Step8 も同じモデルになる）
python run_all.py --step6-model gemini-2.5-pro

# Step8 だけ別モデルにする（Step6 は先頭モデル or --step6-model）
python run_all.py --step8-model gpt-5.1-2025-11-13

# Step6/Step8 を両方指定（異なるモデルでも可）
python run_all.py --step6-model gemini-2.5-pro --step8-model gpt-5.1-2025-11-13

# Step6 はローカル、Step8 は非ローカル（Step6 の JSON を Step8 用にコピー）
python run_all.py --step6-model local-model --step8-model gpt-4o-mini-2024-07-18
```

### 実行予定モデルの確認（preview）
```bash
# 例: Step8 を gpt-4o-mini で実行する想定のプレビュー
python run_all.py --preview-queries --step8-model gpt-4o-mini-2024-07-18
```

## Step6 プロンプトを一括生成して保存する（prompts ディレクトリ）
### 機能概要（何をするか）
- Step6 の **プロンプト本文を事前に展開して保存** する機能です。
  - `out/<timestamp>/shared/yaml_integrate` にある統合YAMLから、各 BioProject の Step6 プロンプト文面を生成します。
  - LLMの実行は行わず、**プロンプト確認・外部実行・監査用**に使えます。
  - 参照する設定:
    - `config.yaml`（分類カテゴリや検索キーワード定義）
    - `config/prompts.yaml`（Step6のテンプレート）
  - 生成物:
    - `<output-dir>/<ID>_prompt.txt`
    - `<output-dir>/json/<ID>_meta.json`

```bash
# 例: 20251207_004210 の共有結果に対して実行
python scripts/render_step6_prompts.py \
  --input-root out/20251207_004210/shared/yaml_integrate \
  --output-dir out/20251207_004210/shared/prompts
```

出力先:
- `out/20251207_004210/shared/prompts/<ID>_prompt.txt` … 完全展開済みのStep6プロンプト
- `out/20251207_004210/shared/prompts/json/<ID>_meta.json` … 生成メタ情報

## Step8 だけ別モデルで Markdown を再生成する
```bash
# リポジトリ直下で
BASE="$(pwd)"

# 1) 新しい出力先を用意（例: gpt-5.1 用）
export WF_OUT_BASE="$BASE/out/20251207_004210/gpt-5_1"
mkdir -p "$WF_OUT_BASE/json"

# 2) 既存の分類結果（例: gemini-2.5-pro）をコピー
rsync -a "$BASE/out/20251207_004210/gemini-2_5-pro/json/" "$WF_OUT_BASE/json/"

# 3) 共有YAMLは共通の shared を参照
export WF_SHARED_BASE="$BASE/out/20251207_004210/shared"

# 4) Step8 で使うモデルを指定
export WF_MODEL_NAME="gpt-5.1-2025-11-13"

# 5) Step7: ID 抽出 & YAML コピーを新しい出力先に生成
python steps/step7_extract_category_ids.py

# 6) Step8: 指定モデルで Markdown 生成
python steps/step8_generate_markdown_summary.py

# （参考）Step9/10 はモデル名不要。WF_OUT_BASE を切り替えて実行すればOK
# export WF_OUT_BASE="$BASE/out/20251207_004210/gpt-5_1"
# python steps/step9_convert_step8_md_to_tsv.py
# python steps/step10_map_sample_to_runs.py
```

## ナビゲーション
- [前へ](04_workflow_ja.md)
- [次へ](06_evaluation_ja.md)
