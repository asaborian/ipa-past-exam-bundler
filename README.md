# ipa-past-exam-bundler

IPA公式サイトの過去問PDFから、読みたい問題だけを1問ずつ抜き出して、勉強用の1冊にまとめるツールです。

問題・解答例・採点講評をこの順に並べたPDFが、問題ごとに作られます。ページはA4縦にそろえ、上部に問題名のヘッダを付けます。

> 非公式ツールです。IPAとは関係ありません。

## まずイメージ

### 入力は、こんな一覧表です

<p align="center">
  <img src="docs/images/input-csv.png" alt="input.csvの表形式イメージ" width="760">
</p>

`input.csv.example` の冒頭8行を表形式で描いたものです。列幅の都合で一部省略しています。Excelなどの表計算ソフトでも編集できます。列の書き方の詳細は [docs/INPUT_FORMAT.md](docs/INPUT_FORMAT.md) を見てください。

### 出力は、ヘッダ付きの1問1冊PDFです

問題冊子・解答例・採点講評から、指定した1問のページだけを切り分けて1つにまとめます。下に、生成されたPDFの全ページ（1問分・全5ページ）を省略せずに並べます。上部のヘッダ帯は本ツールで付加しています。

<p align="center">
  <img src="docs/sample/pdf-pages/sample-002-p1.png" alt="生成されたPDF 1ページ目（問題）" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-002-p2.png" alt="生成されたPDF 2ページ目（問題）" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-002-p3.png" alt="生成されたPDF 3ページ目（問題）" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-002-p4.png" alt="生成されたPDF 4ページ目（解答例）" width="560">
</p>

<p align="center">
  <img src="docs/sample/pdf-pages/sample-002-p5.png" alt="生成されたPDF 5ページ目（採点講評）" width="560">
</p>

PDFファイル自体は [docs/sample/sample-002.pdf](docs/sample/sample-002.pdf) です。解答例と採点講評のページは他の問と同一ページに載っているため、他問の内容も映ります。

出典：平成21年度秋期 応用情報技術者試験 午後 問4「利用者認証」、独立行政法人情報処理推進機構（IPA）。上部のヘッダ帯は本ツールで付加し、ページの切り分けは本ツールで行っています。

```text
output/
├── records/          # 問題ごとのPDF
├── bundled.pdf       # 全体を1つにまとめたPDF
├── report.csv        # 処理結果の一覧
└── run.log           # 実行ログ
```

### 読み物として読むこともできます

切り分けたPDFを、会話劇形式の物語に書き直すと、このように読めます（作例。攻撃の段階を小さな図で示しています）。

> テストサーバ上のページを閲覧すると、無関係のWebサイトにリダイレクトされる。担当者が確認すると、見覚えのないJavaScriptコードが埋め込まれていた。「いつ、誰が埋め込んだのか」——調査は、盗まれたFTPパスワードの線から始まった。

```mermaid
flowchart TD
  A["改ざんサイトを閲覧"] --> B["送り込みサイトへ<br/>リダイレクト"]
  B --> C["不正プログラムで感染"]
  C --> D["FTP認証情報を窃取"]
  D --> E["サイトを改ざん"]
```

このような物語形式のファイル（`output/stories/`）は、bundler.py の標準出力ではありません。PDFを取り出したあとに書き直すことで作る、勉強用の読み物です。上のPDF（問4）の物語全文は [docs/sample/story-002.md](docs/sample/story-002.md) に載せています。

## 使い始め方（3ステップ）

準備するものは、Python 3.12 と、画像PDFの文字を読むための `tesseract`（日本語データ付き）です。インターネット接続も必要です。

### 1. インストール（初回のみ）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
sudo apt-get install tesseract-ocr tesseract-ocr-jpn   # Ubuntu/Debianの場合
# macOS: brew install tesseract tesseract-lang
```

Windowsでは未確認です。`(.venv)` と表示されれば仮想環境は有効です（終了は `deactivate`）。

### 2. 一覧表を作る

```bash
cp input.csv.example input.csv
```

1行目（ヘッダ）は変えず、2行目以降に集めたい過去問を書きます。

### 3. 選んで実行する

まずサンプルで試すなら、そのまま全行を処理します。

```bash
python3 bundler.py --all
```

行を選んで処理したいときは、`selection.json` の `rows` に行番号を書きます（初期状態では空なので、何も処理されません）。

```json
{ "rows": [1, 2, 3] }
```

```bash
python3 bundler.py          # rows の行だけ処理
python3 bundler.py --all    # 全行処理
```

初回はダウンロードとOCRで時間がかかります。2回目以降は `cache/` が効いて速くなります。実行するたびに前回の生成PDFは消えるので、残したいPDFは先にコピーしてください。

## 出力の見方

- `report.csv` の `status`：`ok` 成功 / `skip` 対象外 / `error` 失敗（理由は `reason` 列）
- `review` 列に文字が入った行は要確認です。PDFは出ていますが、ページ範囲を目視で確認してください
- うまくいかないときは、まず `output/run.log` と `report.csv` の `reason` を見てください

## 対象外・制限

- 平成20年度以前、令和5年度以降のFE/SG（CBT移行）はスキップされます
- 午前問題は対象外です
- OCRは誤読することがあります（`review` 列に記録されます）
- 解答例・採点講評で1ページに複数の問が載る冊子では、同一ページ内の他問の内容も含まれます

## 詳しい情報

- 入力CSVの書き方：[docs/INPUT_FORMAT.md](docs/INPUT_FORMAT.md)
- 仕様・判定方法・キャッシュ・オプション・トラブルシューティング：[docs/DETAILS.md](docs/DETAILS.md)
- 言葉の意味：[docs/GLOSSARY.md](docs/GLOSSARY.md)
