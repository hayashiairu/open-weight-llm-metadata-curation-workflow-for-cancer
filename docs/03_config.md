<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="03_config_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 03_config.md

## Minimum required settings
### config.yaml
- **Search condition (either)**
  - Set `search.keywords` (e.g., `Organism`, `Category1`, etc.)
  - Or set `search.bioproject_term` and `search.gse_term` directly
- **LLM setting (either)**
  - Define at least one `name` in `llm.models`
  - Or set `llm.model` (defaults to `local-model` if not set)

### config/prompts.yaml (only when you want to override)
- Prompts used for Step6 (project classification) and Step8 (table markdown generation) are read from `config/prompts.yaml`.
- Rather than replacing the file, **editing the instructions inside this file changes the prompts in use**. If you want to change prompts, refer to `config/prompts.yaml` first.
- If `config/prompts.yaml` is absent, **built-in defaults** are used.
- Specify which step templates to use under `step6` / `step8`.
  - If you use Step6, `step6.template` is required.
  - If you use Step8, `step8.template` is required.
- `system` is **recommended** (execution works without it, but quality may degrade).
- **What to edit**:
  - Change classification criteria → edit `step6.template`
  - Change output format/fields → edit `step8.template`
  - Change role/instructions → edit `step6.system` / `step8.system`

Example (minimum structure):
```yaml
step6:
  system: "<optional: role and output constraints>"
  template: "<required: Step6 prompt template>"
step8:
  system: "<optional: role and output constraints>"
  template: "<required: Step8 prompt template>"
```

## Key points first
- In most cases, you only need to change **search terms (`search.keywords`)**.
- Everything else can run with **defaults**.
- Note: `WF_MODEL_NAME` must match a `name` under `llm.models` in `config.yaml` (e.g., `gpt-5.1-2025-11-13` / `gemini-2.5-pro`). Unknown names fall back to local and may trigger LM Studio errors.

Example (config.yaml):
```yaml
llm:
  models:
    - name: gpt-5.1-2025-11-13
      provider: openai
    - name: gemini-2.5-pro
      provider: gemini
```

## Purpose
- Summarize key settings in `config.yaml` and their impacts.

## Main keys
- `inputs.ids_file`: PRJ ID list file (one ID per line). Default is `../ids.txt`.
- `inputs.ena_fields`: ENA fields to retrieve. Use `all` for all fields.
- `network.ncbi_email`: Email for NCBI Entrez (can be set via env).
- `network.ncbi_api_key`: NCBI API key (can be set via env).
- `network.polite_delay_with_key`: Sleep seconds when API key is present.
- `network.polite_delay_without_key`: Sleep seconds when API key is absent.
- `llm.base_url`: LLM endpoint URL (e.g., `http://127.0.0.1:1234`).
- `llm.provider`: Default is `local`. Set `openai` / `gemini` to use those APIs for Step6/Step8.
- `llm.model`: Model name (e.g., `openai/gpt-oss-120b`).
- `llm.temperature`: Generation temperature.
- `llm.max_tokens`: Token cap.
- `llm.models`: Multiple model definitions. Use `WF_MODEL_NAME` to select a matching `name`.
  - Each entry can override `provider` / `base_url` / `max_output_tokens` / `api_key_env` / `organization` / `project`.
- `llm.vote_runs`: Number of votes in Step6 (odd recommended).
- `llm.vote_mode`: `sequential` or `interleave`.
- `llm.concurrency`: Parallel worker count for Step6/Step8 (1=sequential).
- `llm.concurrency_max`: Upper bound when `concurrency` is `auto` (optional).
- `llm.parallel_models`: Model ID list for parallel execution (comma-separated or array).
- `llm.reasoning.effort`: List of `low`/`medium`/`high`.
- `llm.reasoning.allowed_for`: Model names that allow reasoning_level (partial match).
- `paths.*`: Output/log/intermediate paths.
- `run.resume_llm`: Whether to resume interrupted LLM runs.
- `run.batch_size`: Parallel batch size for LLM inference.
- `search.keywords`: Categories for query generation (see `docs/07_search_terms.md`).

## LLM Parallel Execution (Step6/Step8)
### Purpose
- Parallel LLM inference is available for Step6/Step8, but it may not improve speed.

### Assumptions
- Set `llm.concurrency` to 2+ to enable project-level parallelism.
- Speedups are not guaranteed with parallelism; start with a single model run.
- For true parallelism on LM Studio, load **multiple instances with different model IDs**.
- In parallel mode, project ordering is non-deterministic and `vote_mode` ordering is not guaranteed.

### Auto detection (auto)
- Set `llm.concurrency: auto` / `llm.parallel_models: auto` to **auto-detect from LM Studio**.
- Order: `lms ps --json` → `/v1/models`.
- If detection fails, it falls back to **single model + concurrency=1**.

### Inputs
- `config.yaml`: `llm.concurrency`, `llm.parallel_models`, `llm.concurrency_max`
- Environment overrides:
  - `LLM_CONCURRENCY`, `LLM_PARALLEL_MODELS`
  - `LLM_CONCURRENCY_MAX`
  - `WF_STEP6_CONCURRENCY`, `WF_STEP6_PARALLEL_MODELS`
  - `WF_STEP6_CONCURRENCY_MAX`
  - `WF_STEP8_CONCURRENCY`, `WF_STEP8_PARALLEL_MODELS`
  - `WF_STEP8_CONCURRENCY_MAX`

### Outputs
- Output directory structure is **unchanged** (`out/<timestamp>/<model-slug>/...`).
- Logs are appended under existing `logs/` directories.

### Processing Overview
- Uses `ThreadPoolExecutor` with a shared queue to process projects concurrently.
- Each model has a single worker, and the **next idle model pulls the next task** (dynamic assignment).

### Usage
1) Auto-detect in `config.yaml` (recommended)
```yaml
llm:
  concurrency: auto
  # concurrency_max: 4
  parallel_models: auto
```
2) Fixed values in `config.yaml`
```yaml
llm:
  concurrency: 4
  parallel_models:
    - openai/gpt-oss-20b
    - openai/gpt-oss-20b:2
    - openai/gpt-oss-20b:3
    - openai/gpt-oss-20b:4
```
3) Override with environment variables
```bash
LLM_CONCURRENCY=4 \
LLM_PARALLEL_MODELS=openai/gpt-oss-20b,openai/gpt-oss-20b:2,openai/gpt-oss-20b:3,openai/gpt-oss-20b:4 \
python steps/step6_classify.py
```

## API keys
- For API mode, set the following in `.env` (or env vars):
  - `OPENAI_API_KEY`
  - `GEMINI_API_KEY` / `GOOGLE_API_KEY`
- `run_all.py` and each Step script auto-load `.env` on startup (`python-dotenv` required).
- See `.env.example` for an example template.
- Dependencies are reproduced with `uv.lock` (preferred) or `requirements.txt` (alternative).

## Navigation
- [Previous](02_lm_studio.md)
- [Next](04_workflow.md)
