<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="05_run_step6_8_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 05_run_step6_8.md

## Purpose
- Summarize how to re-run Step6/7/8 on already retrieved data.

## Prerequisites
- Retrieved data already exists under `out/<timestamp>/...`
- Set `WF_OUT_BASE` / `WF_SHARED_BASE` / `WF_MODEL_NAME` as needed

## Step6: Re-run classification on existing data
```bash
# Run classification with a different model (local model via LM Studio)
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
python steps/step6_classify.py

# Note: For local models, you can omit `WF_MODEL_NAME`.
# The first entry in `config.yaml` > `llm.models` (or `llm.model`) is used by default.
# Set `export WF_MODEL_NAME="<model_name>"` only when you want to explicitly choose a local model.

# Run classification with a closed model (OpenAI; model name configured in config.yaml)
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
export WF_MODEL_NAME="gpt-4o-mini-2024-07-18"
python steps/step6_classify.py

# Run classification with a closed model (Gemini; model name configured in config.yaml)
export WF_OUT_BASE="$(pwd)/out/20251207_004210"
export WF_MODEL_NAME="gemini-3-pro-preview"
python steps/step6_classify.py

# Generate Markdown with a different model
export WF_OUT_BASE="$(pwd)/out/20251207_004210/qwen3-30b-a3b-instruct-2507"
export WF_MODEL_NAME="qwen3-30b-a3b-instruct-2507"
python steps/step8_generate_markdown_summary.py
```

```bash
# Run classification with a different model ({timestamp} is the output directory timestamp)
export WF_OUT_BASE="$(pwd)/out/{timestamp}"
python steps/step6_classify.py

# Generate Markdown with a different model ({effective_slug} is detected by Step6)
export WF_OUT_BASE="$(pwd)/out/{timestamp}/{effective_slug}"
export WF_MODEL_NAME="{effective_slug}"
python steps/step8_generate_markdown_summary.py
```

## Step6: Re-run only failed projects
```bash
### GPT
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gpt-3_5-turbo-0125"
python steps/step6_classify.py --ids-file out/20251207_004210/gpt-3_5-turbo-0125/logs/step6_failed_ids.txt

### Gemini
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gemini-2_5-flash"
python steps/step6_classify.py --ids-file out/20251207_004210/gemini-2_5-flash/logs/step6_failed_ids.txt
```

## Step7/8: Regenerate Markdown from existing model outputs
### Example 1: Closed model (gemini-2.5-pro)
```bash
# 1) Set output locations (model-specific directory + shared directory)
export WF_OUT_BASE="$(pwd)/out/20251207_004210/gemini-2_5-pro"
export WF_SHARED_BASE="$(pwd)/out/20251207_004210/shared"
export WF_MODEL_NAME="gemini-2.5-pro"

# 2) Extract category IDs + copy YAML (Step7)
python steps/step7_extract_category_ids.py

# 3) Generate Markdown (Step8)
python steps/step8_generate_markdown_summary.py
```

### Example 2: Local model (e.g., qwen3-30b-a3b-instruct-2507)
```bash
export WF_OUT_BASE="$(pwd)/out/20251207_004210/qwen3-30b-a3b-instruct-2507"
export WF_SHARED_BASE="$(pwd)/out/20251207_004210/shared"
export WF_MODEL_NAME="qwen3-30b-a3b-instruct-2507"

python steps/step7_extract_category_ids.py
python steps/step8_generate_markdown_summary.py
```

## Use run_all to set Step6/Step8 models independently
```bash
# Set Step6 only (Step8 uses the same model)
python run_all.py --step6-model gemini-2.5-pro

# Set only Step8 to a different model (Step6 uses the first model or --step6-model)
python run_all.py --step8-model gpt-5.1-2025-11-13

# Set both Step6 and Step8 (can be different)
python run_all.py --step6-model gemini-2.5-pro --step8-model gpt-5.1-2025-11-13

# Step6 uses local, Step8 uses non-local (copy Step6 JSON for Step8)
python run_all.py --step6-model local-model --step8-model gpt-4o-mini-2024-07-18
```

### Preview scheduled models
```bash
# Example: preview Step8 with gpt-4o-mini
python run_all.py --preview-queries --step8-model gpt-4o-mini-2024-07-18
```

## Batch-generate Step6 prompts (prompts directory)
### What this does
- Pre-renders and saves the **Step6 prompt text** for each project.
  - It reads integrated YAML files under `out/<timestamp>/shared/yaml_integrate`.
  - It does NOT run the LLM; it is for prompt inspection, external execution, or auditing.
  - Referenced configs:
    - `config.yaml` (classification categories and search keywords)
    - `config/prompts.yaml` (Step6 template)
  - Outputs:
    - `<output-dir>/<ID>_prompt.txt`
    - `<output-dir>/json/<ID>_meta.json`

```bash
# Example: run for the shared results of 20251207_004210
python scripts/render_step6_prompts.py \
  --input-root out/20251207_004210/shared/yaml_integrate \
  --output-dir out/20251207_004210/shared/prompts
```

Outputs:
- `out/20251207_004210/shared/prompts/<ID>_prompt.txt` … fully rendered Step6 prompt
- `out/20251207_004210/shared/prompts/json/<ID>_meta.json` … metadata

## Regenerate Markdown with a different Step8 model only
```bash
# At repository root
BASE="$(pwd)"

# 1) Create a new output directory (e.g., for gpt-5.1)
export WF_OUT_BASE="$BASE/out/20251207_004210/gpt-5_1"
mkdir -p "$WF_OUT_BASE/json"

# 2) Copy existing classification results (e.g., gemini-2.5-pro)
rsync -a "$BASE/out/20251207_004210/gemini-2_5-pro/json/" "$WF_OUT_BASE/json/"

# 3) Reuse shared YAML outputs
export WF_SHARED_BASE="$BASE/out/20251207_004210/shared"

# 4) Set the Step8 model
export WF_MODEL_NAME="gpt-5.1-2025-11-13"

# 5) Step7: extract IDs & copy YAML into the new output
python steps/step7_extract_category_ids.py

# 6) Step8: generate Markdown with the specified model
python steps/step8_generate_markdown_summary.py

# (Reference) Step9/10 do not require model name. Switch WF_OUT_BASE and run.
# export WF_OUT_BASE="$BASE/out/20251207_004210/gpt-5_1"
# python steps/step9_convert_step8_md_to_tsv.py
# python steps/step10_map_sample_to_runs.py
```

## Navigation
- [Previous](04_workflow.md)
- [Next](06_evaluation.md)
