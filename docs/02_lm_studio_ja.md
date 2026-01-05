<table>
	<thead>
		<tr>
			<th style="text-align:center"><a href="02_lm_studio.md">English</a></th>
			<th style="text-align:center">日本語</th>
		</tr>
	</thead>
</table>

# 02_lm_studio_ja.md

## 目的
- LM Studio を使ってローカルモデルを実行するための最小手順を示す。

## 事前確認
- LM Studio を経由して **open-weight model をダウンロード** する必要があります（ファイルサイズが大きい）。
- 実行に必要な **マシンスペック（CPU/GPU、RAM、ディスク容量）** を満たすことを確認してください。
- 公式サイト: 
```
https://lmstudio.ai/
```

## 注意
- アプリのバージョン更新により、UIが多少変更される可能性があります。


## APP Setting
- キーボード `⌘ + ,` を押して設定を開く（or 右下の歯車アイコンをクリック）
- User Interface Complexity Level → `Power User` or `Developper` → Side bar が表示される

![LM Studio UI](../images/LMStudio_1.png)

## モデルのダウンロード方法
- キーボード `⌘ + Shift(⇧) + M` を押して設定を開く（or Side bar の `Discover` をクリック）
- モデル名で検索して、右下のダウンロードをクリック
- Side bar の `My Models` で確認、管理

![LM Studio UI](../images/LMStudio_2.png)

## APIローカルホストサーバーの準備
- Side bar の `Developper` をクリック
- キーボード `⌘ + L` を押してモデルをロードする画面を開く
- 使用するモデルを選択してロード
- `Status: Running` を On にする


![LM Studio UI](../images/LMStudio_3.png)

## ナビゲーション
- [前へ](01_setup_ja.md)
- [次へ](03_config_ja.md)
