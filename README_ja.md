<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="README.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# open-weight-llm-metadata-curation-workflow

公共データベース（GEO, Bioproject）のRNA-seq実験に関するメタデータの取得と、Open-weight LLM を用いたキュレーションを支援するワークフローです（一部のクローズドモデルもAPI-keyがあれば利用可能なように設計、ただしクローズドモデルは処理するごとに従量課金）。

## Workflow overview
設定したキーワードから検索式をワークフロー実行時に自動で作成し、データベースからメタデータを取得します。
取得した情報をLLMで分類し、最終的にMarkdown形式の要約を生成します。

## Quickstart
- 依存関係は `uv.lock` を優先し、`requirements.txt` は代替手段として提供します。

```bash
# macOS (Homebrew) の場合:
brew install uv
uv --version

uv sync
source .venv/bin/activate
# 以下のスクリプト実行前に、事前にLM Studio でローカルLLMをダウンロードしてロードしておく
python run_all.py
```

## Documentation（日本語）
- [docs/01_setup_ja.md](docs/01_setup_ja.md)
- [docs/02_lm_studio_ja.md](docs/02_lm_studio_ja.md)
- [docs/03_config_ja.md](docs/03_config_ja.md)
- [docs/04_workflow_ja.md](docs/04_workflow_ja.md)
- [docs/05_run_step6_8_ja.md](docs/05_run_step6_8_ja.md)
- [docs/06_evaluation_ja.md](docs/06_evaluation_ja.md)
- [docs/07_search_terms_ja.md](docs/07_search_terms_ja.md)
- [docs/08_notes_ja.md](docs/08_notes_ja.md)

## License
- MIT License
