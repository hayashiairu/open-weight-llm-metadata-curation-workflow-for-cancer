<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="08_notes.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 08_notes_ja.md

## 目的
- 代表的な注意点とつまずきポイントを整理する。

## 注意事項（README記載の内容）
- 実行前に検索キーワードを指定する（`config.yaml` を編集）。
- プロンプトは目的に応じて変更する（`config/prompts.yaml` を編集）。
- 出力要素を変更する場合、プログラム改変が必要になる。
- 実行テストは Mac OS環境のみで確認している。
- モデルの並列実行の機能はあるが、必ずしもタスクの実行速度向上には貢献しないため、一つのモデルのみをロードして実行することを推奨する。
- gpt-oss モデルのみ推論レベル `low` / `medium` / `high` を指定可能。
- 推論レベルが高いほど処理時間は長くなるが、精度が良くなる傾向。
- Step6 は `llm.vote_runs` 回の多数決で確定。
  - run の JSON は `out/<timestamp>/<model>/reasoning_<effort>/json_runs/<BioProject>/run_XX.json`
  - 最終 JSON に `meta.vote_summary` が付与される。
- 連続実行順は `llm.vote_mode` で切替。
  - `sequential`: 同一IDを連続処理
  - `interleave`: 各IDを交互に処理

## ログの場所
- `out/<timestamp>/<model>/logs/`
- `logs/`（存在する場合）

## ナビゲーション
- [前へ](07_search_terms_ja.md)
