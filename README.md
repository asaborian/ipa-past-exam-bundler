# ipa-past-exam-bundler

このツールは、IPA資格試験の勉強をサポートするツールです。

特に、テキスト『情報処理安全確保支援士「専門知識＋科目B」の重点対策』各章の学習方法として示された図表『この章のテーマに関連する過去問題』を、効率的に学習するために開発しました。

> 非公式ツールです。IPAとも、テキストの出版社とも関係ありません。

## 使い方

`input.csv` に、学習対象の過去問を入力します。

<p align="center">
  <img src="docs/images/input-csv.png" alt="input.csvの表形式イメージ" width="760">
</p>

`input.csv.example` の冒頭8行を表形式で描いたものです（列幅の都合で一部省略しています）。Excelなどの表計算ソフトでも編集できます。列の書き方の詳細は [docs/INPUT_FORMAT.md](docs/INPUT_FORMAT.md) を見てください。

> テキストの図表『この章のテーマに関連する過去問題』から一覧を起こす場合、自分のテキストを写真撮影したりスキャンしたりして、私的利用の目的でAIに読み込ませ、`input.csv` の作成に必要な事実情報（年度・試験区分・問番号・タイトル）だけを取り出す使い方があります。ただし、**教材のページ画像や本文そのものを公開したり、第三者に配布したりしないでください。** AIサービスに渡す場合は、次の点を確認してください。本人だけがアクセスでき、入力内容をモデルの学習に使わず、処理後に削除できるサービスを選んでください。一方で、入力内容をモデルの学習に利用する条項があるサービス、ほかの利用者と共有される仕組みのサービス、削除しても残り続けたり保持期間が明記されていなかったりするサービスへ渡すことは避けてください。

ツールを実行すると、`input.csv` で指定した過去問をIPA公式サイトから取得し、問題ごとに「問題文 → 解答例 → 採点講評」の順に読めるPDFを生成します。

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p1.png" alt="生成されたPDF 1ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p2.png" alt="生成されたPDF 2ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p3.png" alt="生成されたPDF 3ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p4.png" alt="生成されたPDF 4ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p5.png" alt="生成されたPDF 5ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p6.png" alt="生成されたPDF 6ページ目" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p7.png" alt="生成されたPDF 7ページ目（解答例）" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-sc7-p8.png" alt="生成されたPDF 8ページ目（採点講評）" width="560">
</p>

上の画像は、生成されたPDF1問分（全8ページ）の全文です。PDFファイル自体は [docs/sample/sample-sc7.pdf](docs/sample/sample-sc7.pdf) にも載せています。8ページ目は他の問と同一ページに載っている採点講評のため、他問（問2・問3）の内容も含みます。サンプルに選んだ問題は、テキストの図表『この章のテーマに関連する過去問題』には掲載されていない問題です。

> **出典：**令和7年度秋期 情報処理安全確保支援士試験 午後 問1「コンサルティング業務で利用するSaaS」（8ページ目は午後 問1〜問3の採点講評）、独立行政法人情報処理推進機構（IPA）。上部のヘッダ帯の付加、ページの切り分け、画像化は本ツールによる加工です。詳しくは [NOTICE.md](NOTICE.md) を参照してください。

### 発展的な使い方：物語形式に再構成する

生成したPDFは、AIツールを用いることでストーリー形式の読み物に再構成し、より効率的に知識を学ぶこともできます。

※問題の件数が多い場合は、利用できるモデルの上限や料金を確認したうえで選んでください。スキャンPDFをそのまま画像で渡すと消費が大きくなるため、事前にローカルのOCRキャッシュからテキストを書き出し、章ごとに会話を分けて進めるのがおすすめです。

手順:

```bash
# 1. OCRキャッシュとPDFから問題ごとのテキストを書き出す（output/texts/）
python3 scripts/export_exam_texts.py

# 2. 下のプロンプトをAIツールに渡し、章ごとにストーリーを生成する（output/stories/）

# 3. 章まとめファイルをクリーンに再生成する（output/stories/by-chapter/）
python3 scripts/rebuild_by_chapter.py --chapter 3   # 全章なら --chapter を外す
```

プロンプト例（AIツールに渡す文面の例です。`第N章` は対象章に変えてください）:

```text
第N章の対象ファイルを output/texts/ から1ファイルずつ読み、SC試験の学習用の読み物にしてください。
作り方は output/stories/共通ルール.md に従ってください。

- 入力は原則 output/texts/ の .txt を使うこと（画像トークン節約のため、PDFはそのまま開かない）
- OCRテキストだけでは図表や手順が読み取れない問題のみ、対応する output/records/*.pdf の該当ページを画像で確認すること
- 既存の output/stories/ の物語ファイルは読まない・参考にしないこと
- 1ファイル書き終えるたびに文字数・見出し・mermaid図・禁止表現を確認すること
- 全件完了後、python3 scripts/rebuild_by_chapter.py --chapter N を実行して章まとめを再生成すること
```

この問題（問1）の物語全文は [docs/sample/story-sc7.md](docs/sample/story-sc7.md) に載せています。出典は上記と同じIPAの過去問題で、原文を改変して物語形式に再構成したものです。物語ファイル（`output/stories/`）は、bundler.py の標準出力ではありません。

## インストール方法

準備するものは、Python 3.12 と、画像PDFの文字を読むための `tesseract`（日本語データ付き）です。インターネット接続も必要です。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
sudo apt-get install tesseract-ocr tesseract-ocr-jpn   # Ubuntu/Debianの場合
# macOS: brew install tesseract tesseract-lang
```

Windowsでは未確認です。`(.venv)` と表示されれば仮想環境は有効です（終了は `deactivate`）。

## 詳しい使い方

まず一覧表を作ります。

```bash
cp input.csv.example input.csv
```

1行目（ヘッダ）は変えず、2行目以降に集めたい過去問を書きます。

次に実行します。基本的には全行を処理する `--all` を想定しています。サンプルで試す場合もこちらです。

```bash
python3 bundler.py --all    # 全行処理
```

行を指定して処理したいときは、`selection.json` の `rows` に行番号を書いてから実行します（初期状態では空なので、`--all` を付けない限り何も処理されません）。

```json
{ "rows": [1, 2, 3] }
```

```bash
python3 bundler.py          # rows の行だけ処理
```

初回はダウンロードとOCRで時間がかかります。2回目以降は `cache/` が効いて速くなります。実行するたびに前回の生成PDFは消えるので、残したいPDFは先にコピーしてください。

生成されるものは次のとおりです。

```text
output/
├── records/          # 問題ごとのPDF
├── bundled.pdf       # 全体を1つにまとめたPDF
├── report.csv        # 処理結果の一覧
└── run.log           # 実行ログ
```

`report.csv` の `status` は、`ok`（成功）/ `skip`（対象外）/ `error`（失敗。理由は `reason` 列）です。`review` 列に文字が入った行は要確認で、PDFは出ていますがページ範囲を目視で確認してください。うまくいかないときは、まず `output/run.log` と `report.csv` の `reason` を見てください。

対象外となるのは、次の場合です。

- 平成20年度以前
- 令和5年度以降のFE/SG（CBT移行）
- 午前問題

制限は次のとおりです。

- OCRは誤読することがあります（`review` 列に記録されます）
- 解答例・採点講評で1ページに複数の問が載る冊子では、同一ページ内の他問の内容も含まれます

詳しい情報はこちらです。

- 入力CSVの書き方：[docs/INPUT_FORMAT.md](docs/INPUT_FORMAT.md)
- 仕様・判定方法・キャッシュ・オプション・トラブルシューティング・ページ範囲の直し方：[docs/DETAILS.md](docs/DETAILS.md)
- 言葉の意味：[docs/GLOSSARY.md](docs/GLOSSARY.md)
