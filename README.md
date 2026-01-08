<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="README_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# open-weight-llm-metadata-curation-workflow

This workflow retrieves RNA-seq metadata from public databases (GEO, BioProject) and supports curation using open-weight LLMs (some closed models can also be used if you have API keys, but closed models are billed per use).

## Workflow overview
Search terms are generated automatically from configured keywords, and metadata is retrieved from public databases.
The retrieved information is classified by LLMs and summarized into Markdown outputs.

## Quickstart
- Dependencies are reproduced primarily with `uv.lock`, with `requirements.txt` provided as an alternative.

```bash
# macOS (Homebrew):
brew install uv
uv --version

uv sync
source .venv/bin/activate
# Before running the scripts below, download and load a local LLM in LM Studio
python run_all.py
```

## Documentation (English)
- [docs/01_setup.md](docs/01_setup.md)
- [docs/02_lm_studio.md](docs/02_lm_studio.md)
- [docs/03_config.md](docs/03_config.md)
- [docs/04_workflow.md](docs/04_workflow.md)
- [docs/05_run_step6_8.md](docs/05_run_step6_8.md)
- [docs/06_evaluation.md](docs/06_evaluation.md)
- [docs/07_search_terms.md](docs/07_search_terms.md)
- [docs/08_notes.md](docs/08_notes.md)

## License
- MIT License
