<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="06_evaluation_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 06_evaluation.md

## Purpose
- Summarize how to run evaluation/visualization scripts for Step6 classification outputs and the required inputs.

## Required input files
### Required
- `evaluation/input/curated_ground_truth.csv` (ground-truth labels)

### Generated inputs (used by later steps)
- `evaluation/output/aggregated_treatment_aba.tsv` (aggregation output)
- `evaluation/output/eval_baseline_run/model_eval_metrics.csv` (evaluation metrics)

### Optional
- `evaluation/input/LLM_lists_ref_table.csv` (Open-weight/Closed labeling)
  - Used to label in `scripts/analyze_reasoning_runtime.py`

## Run all
```bash
python scripts/run_eval_pipeline.py \
  --input-root out/20251207_004210 \
  --ground-truth evaluation/input/curated_ground_truth.csv \
  --column treatment.aba \
  --category aba
```

> Note: IDs present in the ground-truth reference file but missing in the aggregated LLM output TSV (e.g., Step6 failures) are counted as misclassifications by default.
> If the search keyword changes, update the `aba` parts in commands, filenames, and columns to match the target keyword.

## Run individually (commands from README)
```bash
# 1) Aggregate model outputs (0/1 flags for treatment.aba)
python scripts/aggregate_model_column.py \
  --input-root out/20251207_004210 \
  --column treatment.aba \
  --id-column Accession \
  --output evaluation/output/aggregated_treatment_aba.tsv

# 2) Evaluate accuracy (compute metrics and plots with baseline)
python scripts/eval_llm_outputs.py \
  --ground-truth-csv evaluation/input/curated_ground_truth.csv \
  --aggregated-tsv evaluation/output/aggregated_treatment_aba.tsv \
  --ground-truth-id-column "Project ID" \
  --ground-truth-column GroundTruth \
  --aggregated-id-column Accession \
  --output-dir evaluation/output/eval_baseline_run \
  --include-positive-baseline

# 3) Generate metric bars/scatter plots
python scripts/metrics_bars_and_scatters.py \
  --input evaluation/output/eval_baseline_run/model_eval_metrics.csv \
  --output evaluation/output/figs \
  --baseline-label "Keyword Search Only (Baseline)"

# 4) Summarize reasoning time (by reasoning effort)
python scripts/analyze_reasoning_runtime.py \
  --input-root out/20251207_004210 \
  --output evaluation/output/reasoning_runtime
# Open-weight / Closed labeling requires a reference table:
# Default: evaluation/input/LLM_lists_ref_table.csv (Model Name, Open-Weight Model or Closed Model)
# Use --model-ref-table to override

# 5) Generate precision/recall/F1 (All vs High-confidence) and score distributions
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

## Outputs
- `evaluation/output/eval_baseline_run/` (metrics, confusion counts, etc.)
- `evaluation/output/figs/` (bar/scatter plots)
- `evaluation/output/reasoning_runtime/` (reasoning time summary)
- `evaluation/output/analysis_treatment_score/aba/` (score analysis and distributions)
- Example outputs are available under `evaluation/output/`.

## Navigation
- [Previous](05_run_step6_8.md)
- [Next](07_search_terms.md)
