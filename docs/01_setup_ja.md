<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="01_setup.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 01_setup_ja.md

## 目的
- 実行環境の最小限必要な準備手順を示す。

## クイックスタート
1) 検索式の設定（config.yaml）
例: Arabidopsis thaliana / ABA
```yaml
search:
  keywords:
    Organism: Arabidopsis thaliana
    Category1: ABA, abscisic acid
```
- `search.keywords` を設定すると、スクリプト実行時に検索式が自動生成されます。
- 別の種やキーワードにも対応可能です。

```yaml
# 例1
search:
  keywords:
    Organism: Oryza sativa
    Category1: drought
```

```yaml
# 例2
search:
  keywords:
    Organism: Homo sapiens
    Category1: hypoxia
```

1) LM Studio でモデルをダウンロードし、ローカルでロードして実行できる状態にする（詳細は `docs/02_lm_studio_ja.md` を参照）

2) 環境構築（uv 推奨）
```bash
uv sync
source .venv/bin/activate
```

1) 実行
```bash
python run_all.py
```

## 前提
- Python 3.13
- `uv` を使用（依存関係は `uv.lock` を優先）
- LM Studio を利用して open-weight model をダウンロードし、モデルをロードして実行できる状態にする（ファイルサイズが大きい）
- 実行に必要なマシンスペック（CPU/GPU、RAM、ディスク容量）を満たすことを事前に確認する

## 依存関係の再現方針
- **優先**: `uv.lock` を使って `uv sync` を実行
- **代替**: `requirements.txt` からのインストール

## セットアップ（推奨: uv.lock）
```bash
# 依存関係をロックファイルどおりに同期
uv sync

# 仮想環境を有効化（以降の python コマンドはこのシェル内で実行）
source .venv/bin/activate
```

## セットアップ（代替: requirements.txt）
```bash
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
```

## 参考: ロックファイル生成時のコマンド（通常は不要）
```bash
# 環境準備のためのコマンド（ユーザーは実行不要）
# uv init --bare
# uv python pin 3.13
# uv add -r requirements.txt
```

## 検証
- 仮想環境内で `python` を実行できることを確認してください。

## ナビゲーション
- [次へ](02_lm_studio_ja.md)
