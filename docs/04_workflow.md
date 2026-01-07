<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="04_workflow_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 04_workflow.md

## Purpose
- Describe the end-to-end flow from metadata retrieval to classification and Markdown generation.

## Input/Output overview
- Input: `config.yaml` (search terms and LLM settings)
- Output: artifacts under `out/<timestamp>/...`

## Run the full workflow
```bash
python run_all.py
```

## Processing flow (summary)
- Step1: strict query
- Step1a: GSE probe
- Step1b: ID merge
- Step2: ENA/SRA retrieve
- Step3: summarize (optional)
- Step4: TSV → YAML
- Step5: strict metadata integration
- Step6: LLM classification
- Step7: ID extraction
- Step8: Markdown generation
- Step9/10: conversion/mapping

## Output examples
- `out/<timestamp>/shared/`: shared preprocessing outputs
- `out/<timestamp>/<model>/`: per-model outputs

Example directory layout (`out/20251207_004210`):
```
out/20251207_004210/
├── openai_gpt-oss-20b/
├── openai_gpt-oss-120b/
├── qwen3-30b-a3b-instruct-2507/
├── qwen3-30b-a3b-thinking-2507/
├── ...
└── shared/
```

## Navigation
- [Previous](03_config.md)
- [Next](05_run_step6_8.md)
