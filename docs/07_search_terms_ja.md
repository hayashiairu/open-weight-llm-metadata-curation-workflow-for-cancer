<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="07_search_terms.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 07_search_terms_ja.md

## 目的
- 検索キーワード設定の方法と検索式生成の仕組みを示す。

## 検索キーワードの設定（`config.yaml`）
- `search.keywords` にキーワードを記述すると、検索式が自動生成されます。
- 例: `Organism: Arabidopsis thaliana`、`Category1: ABA, abscisic acid`

## 生成される検索式の例
- `bioproject_term.txt`:
  - `("Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])`
- `gse_term.txt`:
  - `("Expression profiling by high throughput sequencing"[Filter]) AND ("Arabidopsis thaliana"[porgn]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])`

## プレビューで検索式を確認する
`--preview-queries` を使うと、スクリプト実行時に生成される検索式を確認できます。

```bash
python run_all.py --preview-queries

[BioProject term]
("Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])

[GSE term]
("Expression profiling by high throughput sequencing"[Filter]) AND ("Arabidopsis thaliana"[porgn]) AND ("ABA"[All Fields] OR "abscisic acid"[All Fields])
```

補足:
- 出力内容は `config.yaml` の `search.keywords` に応じて変わります。

## 補足
- `scripts/generate_search_terms.py` により自動的に検索式が作成されます。
- `config.yaml` の `search.keywords` を書き換えるだけで、別テーマに対応できます。

## ナビゲーション
- [前へ](06_evaluation_ja.md)
- [次へ](08_notes_ja.md)
