<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="01_setup_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 01_setup.md

## Purpose
- Provide the minimal required setup steps for the execution environment.

## Quick start
1) Configure search terms (`config.yaml`)
Example: Arabidopsis thaliana / ABA
```yaml
search:
  keywords:
    Organism: Arabidopsis thaliana
    Category1: ABA, abscisic acid
```
- When you set `search.keywords`, query strings are generated automatically when you run the scripts.
- You can also target other species or keywords.
```yaml
# Example 1
search:
  keywords:
    Organism: Oryza sativa
    Category1: drought
```

```yaml
# Example 2
search:
  keywords:
    Organism: Homo sapiens
    Category1: hypoxia
```

2) Download models in LM Studio and load them locally (see `docs/02_lm_studio.md`)

3) Environment setup (recommended: uv)
```bash
uv sync
source .venv/bin/activate
```

4) Run
```bash
python run_all.py
```

## Prerequisites
- Python 3.13
- Use `uv` (dependencies are pinned via `uv.lock`)
- Download open-weight models via LM Studio and load them locally (large file size)
- Ensure the machine meets the required specs (CPU/GPU, RAM, storage) before running

## Dependency reproducibility policy
- **Preferred**: run `uv sync` with `uv.lock`
- **Alternative**: install from `requirements.txt`

## Setup (recommended: uv.lock)
```bash
# Sync dependencies exactly as in the lockfile
uv sync

# Activate the virtual environment (run subsequent python commands in this shell)
source .venv/bin/activate
```

## Setup (alternative: requirements.txt)
```bash
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
```

## Reference: commands used when creating the lockfile (usually not needed)
```bash
# Commands for environment preparation (users do not need to run)
# uv init --bare
# uv python pin 3.13
# uv add -r requirements.txt
```

## Validation
- Confirm that `python` runs inside the virtual environment.

## Navigation
- [Next](02_lm_studio.md)
