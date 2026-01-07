<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="04_workflow.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 04_workflow_ja.md

## 目的
- メタデータ取得から分類・Markdown生成までの全体フローを示す。

## 入力/出力の概要
- 入力: `config.yaml`（検索語やLLM設定）
- 出力: `out/<timestamp>/...` に一連の成果物

## run_all による全体実行
```bash
python run_all.py
```

## 処理フロー（概略）
- Step1: strict query
- Step1a: GSE probe
- Step1b: ID merge
- Step2: ENA/SRA retrieve
- Step3: summarize（任意）
- Step4: TSV → YAML
- Step5: strict metadata 統合
- Step6: LLM分類
- Step7: ID抽出
- Step8: Markdown生成
- Step9/10: 変換/マッピング

## 生成物の例
- `out/<timestamp>/shared/`：共有前処理結果
- `out/<timestamp>/<model>/`：モデル別出力

例（`out/20251207_004210` のディレクトリ構成）:
```
out/20251207_004210/
├── openai_gpt-oss-20b/
├── openai_gpt-oss-120b/
├── qwen3-30b-a3b-instruct-2507/
├── qwen3-30b-a3b-thinking-2507/
├── ...
└── shared/
```

## ナビゲーション
- [前へ](03_config_ja.md)
- [次へ](05_run_step6_8_ja.md)
