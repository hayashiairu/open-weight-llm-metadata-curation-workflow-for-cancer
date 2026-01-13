<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="03_config.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 03_config_ja.md

## 必須となる記述（最低限）
### config.yaml
- **検索条件の指定（いずれか）**
  - `search.keywords` を指定（例: `Organism`, `Category1` など）
  - もしくは `search.bioproject_term` と `search.gse_term` を直接指定
- **LLM設定（いずれか）**
  - `llm.models` に最低1件の `name` を定義
  - もしくは `llm.model` を指定（未指定の場合は `local-model` を既定値として使用）

### config/prompts.yaml（変更する場合に書くべき内容）
- Step6（プロジェクト分類）/Step8（表マークダウン作成）のプロンプトは `config/prompts.yaml` に定義された内容が使用される。
- ファイルを置き換えるのではなく、**このファイル内の指示を編集すると使用するプロンプトが変わる**。プロンプトを変更したい場合はまず `config/prompts.yaml` を参照する。
- `config/prompts.yaml` を置かない場合は **内蔵デフォルト** が使われます。
- **どのステップのテンプレートを使うか** を `step6` / `step8` で指定する。
  - Step6を使うなら `step6.template` が必須。
  - Step8を使うなら `step8.template` が必須。
- `system` は **推奨**（空でも実行は可能だが、品質が落ちる可能性がある）。
- **書き換えるべき箇所**:
  - 分類基準を変えたい → `step6.template` を編集
  - 出力形式/項目を変えたい → `step8.template` を編集
  - LLMの役割や前提を変えたい → `step6.system` / `step8.system` を編集

例（構造の最低限）:
```yaml
step6:
  system: "<任意: 役割や出力制約>"
  template: "<必須: Step6の本文テンプレート>"
step8:
  system: "<任意: 役割や出力制約>"
  template: "<必須: Step8の本文テンプレート>"
```

## 先に要点
- 基本的に変更するのは **検索式（`search.keywords`）** だけでOK。
- それ以外は **デフォルトのままでも実行可能**。
- 注意: `WF_MODEL_NAME` は `config.yaml` の `llm.models` にある `name` を指定してください（例: `gpt-5.1-2025-11-13` / `gemini-2.5-pro`）。未定義の名前は local 扱いになり、LM Studio のエラー原因になります。

例（config.yaml の一部）:
```yaml
llm:
  models:
    - name: gpt-5.1-2025-11-13
      provider: openai
    - name: gemini-2.5-pro
      provider: gemini
```

## 目的
- `config.yaml` の主要設定と影響範囲をまとめる。

## 主なキー
- `inputs.ids_file`: PRJ ID のリストファイルパス（1 行 1 ID）。既定は `../ids.txt`。
- `inputs.ena_fields`: ENA 取得フィールド。`all` で全項目。
- `network.ncbi_email`: NCBI Entrez 用のメールアドレス（環境変数でも可）。
- `network.ncbi_api_key`: NCBI API キー（環境変数でも可）。
- `network.polite_delay_with_key`: API キーありの場合の待機秒数。
- `network.polite_delay_without_key`: API キーなしの場合の待機秒数。
- `llm.base_url`: LLM エンドポイント URL（例: `http://127.0.0.1:1234`）。
- `llm.provider`: 既定は `local`。`openai` / `gemini` を指定すると Step6/Step8 が各 API を利用する。
- `llm.model`: 利用モデル名（例: `openai/gpt-oss-120b`）。
- `llm.temperature`: 生成温度。
- `llm.max_tokens`: 生成上限トークン数。
- `llm.models`: 複数モデル定義。`WF_MODEL_NAME` で該当 `name` を選択。
  - 各エントリで `provider` / `base_url` / `max_output_tokens` / `api_key_env` / `organization` / `project` を上書き可能。
- `llm.vote_runs`: Step6 の多数決回数（奇数推奨）。
- `llm.vote_mode`: `sequential` または `interleave`。
- `llm.concurrency`: Step6/Step8 の並列ワーカー数（1=逐次）。
- `llm.concurrency_max`: `concurrency` が `auto` の場合の上限（任意）。
- `llm.parallel_models`: 並列実行で使用する model ID 一覧（カンマ区切り or 配列）。
- `llm.reasoning.effort`: `low`/`medium`/`high` のリスト。
- `llm.reasoning.allowed_for`: reasoning_level を許可するモデル名（部分一致）。
- `paths.*`: 出力/ログ/中間ファイルの保存先。
- `run.resume_llm`: 中断した LLM 実行を再開するか。
- `run.batch_size`: LLM 推論時の並列バッチサイズ。
- `search.keywords`: 検索式生成用カテゴリ（詳細は `docs/07_search_terms_ja.md`）。

## LLM 並列実行（Step6/Step8）
### 目的
- Step6/Step8 の LLM 推論を並列化して実行できる機能。ただし、速度は向上しない可能性がある。

### 前提
- `llm.concurrency` を 2 以上にするとプロジェクト単位で並列実行。
- 並列化しても速度が向上しない場合があるため、まずは単一モデルでの実行を推奨する。
- LM Studio で真の並列処理を狙う場合は **複数インスタンス（model ID が異なる）** のロードが必要。
- 並列実行時はプロジェクト間の処理順が非決定になり、`vote_mode` の順序は保証されない。

### 自動検出（auto）
- `llm.concurrency: auto` / `llm.parallel_models: auto` を指定すると **LM Studio から自動取得**。
- 取得順: `lms ps --json` → `/v1/models`。
- 取得に失敗した場合は **単一モデル + concurrency=1** にフォールバック。

### 入力
- `config.yaml`: `llm.concurrency`, `llm.parallel_models`, `llm.concurrency_max`
- 環境変数（上書き）:
  - `LLM_CONCURRENCY`, `LLM_PARALLEL_MODELS`
  - `LLM_CONCURRENCY_MAX`
  - `WF_STEP6_CONCURRENCY`, `WF_STEP6_PARALLEL_MODELS`
  - `WF_STEP6_CONCURRENCY_MAX`
  - `WF_STEP8_CONCURRENCY`, `WF_STEP8_PARALLEL_MODELS`
  - `WF_STEP8_CONCURRENCY_MAX`

### 出力
- 出力ディレクトリ構成は **従来と同じ**（`out/<timestamp>/<model-slug>/...`）。
- 追加のログは既存の `logs/` 配下へ追記（Step6/Step8 の通常ログと同じ）。

### 処理概要
- `ThreadPoolExecutor` と共有キューでプロジェクト単位の並列処理を行う。
- モデルごとに 1 ワーカーを持ち、**空いたモデルが次タスクを取得**して処理する（動的割当）。

### 使い方
1) `config.yaml` で自動検出（推奨）
```yaml
llm:
  concurrency: auto
  # concurrency_max: 4
  parallel_models: auto
```
2) `config.yaml` で固定指定
```yaml
llm:
  concurrency: 4
  parallel_models:
    - openai/gpt-oss-20b
    - openai/gpt-oss-20b:2
    - openai/gpt-oss-20b:3
    - openai/gpt-oss-20b:4
```
3) 環境変数で上書き
```bash
LLM_CONCURRENCY=4 \
LLM_PARALLEL_MODELS=openai/gpt-oss-20b,openai/gpt-oss-20b:2,openai/gpt-oss-20b:3,openai/gpt-oss-20b:4 \
python steps/step6_classify.py
```

## APIキーの扱い
- API モードを使う場合は `.env` 等に以下を設定:
  - `OPENAI_API_KEY`
  - `GEMINI_API_KEY` / `GOOGLE_API_KEY`
- `run_all.py` と各 Step スクリプトは起動時に `.env` を自動読込（`python-dotenv` が必要）。
- 記入例は `.env.example` を参照。
- 依存パッケージは `uv.lock` 優先で再現し、代替で `requirements.txt` を使用します。

## ナビゲーション
- [前へ](02_lm_studio_ja.md)
- [次へ](04_workflow_ja.md)
