<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="07_search_terms_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 07_search_terms.md

## Purpose
- Explain how to configure search keywords and how query strings are generated.

## Configure search keywords (`config.yaml`)
- When you set `search.keywords`, query strings are generated automatically.
- Example: `Organism: Arabidopsis thaliana`, `Category1: ABA, abscisic acid`

## Example of generated queries
- `bioproject_term.txt`:
  - `("Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])`
- `gse_term.txt`:
  - `("Expression profiling by high throughput sequencing"[Filter]) AND ("Arabidopsis thaliana"[porgn]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])`

## Preview generated queries
Use `--preview-queries` to inspect the search queries generated at runtime.

```bash
python run_all.py --preview-queries

[BioProject term]
("Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])

[GSE term]
("Expression profiling by high throughput sequencing"[Filter]) AND ("Arabidopsis thaliana"[porgn]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])
```

Note:
- Output depends on `config.yaml` → `search.keywords`.

## Notes
- Query strings are generated automatically by `scripts/generate_search_terms.py`.
- You can switch topics by editing `config.yaml` > `search.keywords`.

## Navigation
- [Previous](06_evaluation.md)
- [Next](08_notes.md)
