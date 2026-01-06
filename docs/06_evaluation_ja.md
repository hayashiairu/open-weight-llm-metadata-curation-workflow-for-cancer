<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="06_evaluation.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 06_evaluation_ja.md

## 目的
- 評価・可視化スクリプトの実行方法と必要入力を整理する。

## 必要な入力ファイル
### 必須
- `evaluation/input/curated_ground_truth.csv`（正解ラベル）

### 実行により生成される入力（後続で使用）
- `evaluation/output/aggregated_treatment_aba.tsv`（集計結果）
- `evaluation/output/eval_baseline_run/model_eval_metrics.csv`（評価指標）

### 任意
- `evaluation/input/LLM_lists_ref_table.csv`（Open-weight/Closed 区分用）
  - `scripts/analyze_reasoning_runtime.py` で区分表示する場合に使用

## 一括実行
```bash
python scripts/run_eval_pipeline.py \
  --input-root out/20251207_004210 \
  --ground-truth evaluation/input/curated_ground_truth.csv \
  --column treatment.aba \
  --category aba
```

> Note: 正解ラベルの参照ファイルには存在し、LLM出力集計TSVファイルには存在しないID（Step6失敗など）はデフォルトで「誤判定」として評価に含まれるように、設定しています。除外したい場合は `scripts/eval_llm_outputs.py --ignore-missing` を指定してください。
> 検索時のキーワードが変わる場合は、コマンドやファイル名、カラムの `aba` の部分を対象の検索名に合わせて変更する必要があります。

## 個別実行（README記載コマンド）
```bash
# 1) モデル出力を集計 (treatment.aba の 0/1 フラグ)
python scripts/aggregate_model_column.py \
  --input-root out/20251207_004210 \
  --column treatment.aba \
  --id-column Accession \
  --output evaluation/output/aggregated_treatment_aba.tsv

# 2) 精度評価 (ベースラインを含めて指標算出・グラフ生成)
python scripts/eval_llm_outputs.py \
  --ground-truth-csv evaluation/input/curated_ground_truth.csv \
  --aggregated-tsv evaluation/output/aggregated_treatment_aba.tsv \
  --ground-truth-id-column "Project ID" \
  --ground-truth-column GroundTruth \
  --aggregated-id-column Accession \
  --output-dir evaluation/output/eval_baseline_run \
  --include-positive-baseline

# 3) モデル指標のバー/散布図を生成
python scripts/metrics_bars_and_scatters.py \
  --input evaluation/output/eval_baseline_run/model_eval_metrics.csv \
  --output evaluation/output/figs \
  --baseline-label "Keyword Search Only (Baseline)"

# 4) 推論時間の集計 (reasoning effort 別の統計)
python scripts/analyze_reasoning_runtime.py \
  --input-root out/20251207_004210 \
  --output evaluation/output/reasoning_runtime
# Open-weight / Closed の区分表示には参照表が必要:
# 既定: evaluation/input/LLM_lists_ref_table.csv（Model Name, Open-Weight Model or Closed Model）
# 変更する場合は --model-ref-table で指定

# 5) Precision/Recall/F1 (All vs High-confidence) とスコア分布を生成
python scripts/analyze_treatment_scores.py \
  --input-root out/20251207_004210 \
  --category aba \
  --metrics-csv evaluation/output/eval_baseline_run/model_eval_metrics.csv \
  --aggregated-tsv evaluation/output/aggregated_treatment_aba.tsv \
  --ground-truth-csv evaluation/input/curated_ground_truth.csv \
  --output-dir evaluation/output/analysis_treatment_score/aba \
  --include-tsv-prob \
  --hist-bins 0 0.25 0.5 0.75 1 \
  --save-hist-table
```

## 生成物
- `evaluation/output/eval_baseline_run/`（評価指標・混同行列など）
- `evaluation/output/figs/`（バー・散布図）
- `evaluation/output/reasoning_runtime/`（推論時間の集計結果）
- `evaluation/output/analysis_treatment_score/aba/`（スコア分析・分布図）

## ナビゲーション
- [前へ](05_run_step6_8_ja.md)
- [次へ](07_search_terms_ja.md)
