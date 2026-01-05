<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="08_notes_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 08_notes.md

## Purpose
- Summarize common notes and pitfalls.

## Notes (from README)
- Set search keywords before running (edit `config.yaml`).
- Update prompts as needed (edit `config/prompts.yaml`).
- Changing output fields may require code changes.
- Execution tests have been confirmed only on macOS environments.
- Parallel execution is available, but it does not necessarily improve task execution speed. Therefore, we recommend loading and running a single model instance.
- Only gpt-oss models support reasoning levels `low` / `medium` / `high`.
- Higher reasoning levels usually increase runtime but can improve accuracy.
- Step6 is finalized by majority vote across `llm.vote_runs`.
  - Per-run JSONs: `out/<timestamp>/<model>/reasoning_<effort>/json_runs/<BioProject>/run_XX.json`
  - Final JSON includes `meta.vote_summary`.
- Execution order is controlled by `llm.vote_mode`.
  - `sequential`: process the same ID consecutively
  - `interleave`: alternate across IDs

## Log locations
- `out/<timestamp>/<model>/logs/`
- `logs/` (if present)

## Navigation
- [Previous](07_search_terms.md)
