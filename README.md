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

テキストの図表『この章のテーマに関連する過去問題』から一覧を起こす場合、自分のテキストを写真撮影したりスキャンしたりして、私的利用の目的でAIに読み込ませ、`input.csv` の作成に必要な事実情報（年度・試験区分・問番号・タイトル）だけを取り出す使い方があります。ただし、教材のページ画像や本文そのものを公開したり、第三者に配布したりしないでください。AIサービスに渡す場合は、次の点を確認してください。本人だけがアクセスでき、入力内容をモデルの学習に使わず、処理後に削除できるサービスを選んでください。一方で、入力内容をモデルの学習に利用する条項があるサービス、ほかの利用者と共有される仕組みのサービス、削除しても残り続けたり保持期間が明記されていなかったりするサービスへ渡すことは避けてください。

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

上の画像は、生成されたPDF1問分（全8ページ）の全文です。PDFファイル自体は [docs/sample/sample-sc7.pdf](docs/sample/sample-sc7.pdf) にも載せています。採点講評のページは他の問と同一ページに載っているため、他問の内容も映ります。サンプルに選んだ問題は、テキストの図表『この章のテーマに関連する過去問題』には掲載されていない問題です。

出典：令和7年度秋期 情報処理安全確保支援士試験 午後 問1「コンサルティング業務で利用するSaaS」、独立行政法人情報処理推進機構（IPA）。上部のヘッダ帯は本ツールで付加し、ページの切り分けは本ツールで行っています。

### 発展的な使い方：物語形式に再構成する

生成したPDFは、AIツールを用いることでストーリー形式の読み物に再構成し、より効率的に知識を学ぶこともできます。

※問題の件数が多い場合は、利用できるモデルの上限や料金を確認したうえで選んでください。

プロンプト例（AIツールに渡す文面の例です）:

```text
output/records/ にある全PDFを1ファイルずつ、試験勉強用の読み物に変換してください。

- 会話劇中心の小説形式に再構成し、要所に登場人物の感情（危機感・焦り・切迫感・安堵など）をセリフや行動で見せてください。ただし技術的事実と試験の要点は明確に残し、ぼんやりさせないでください
- 構成は、環境や機器の説明の羅列ではなく、「事象に対して登場人物がどう考え、どう対策したか」を中心にしてください。覚える必要のない細部（機器一覧や設定値の細かい列挙など）は削ってください
- 専門用語は言い換えず、初めて出る難しい用語や時代の言葉には初出の場面で自然な説明を添えてください
- 設問に解答できるだけの理解が得られるよう、解答例の核心はすべて物語の中で触れてください。採点講評は網羅せず、元資料の番号や図表の位置だけを指す言い方はしないでください
- 付録や用語集は付けず、ストーリーだけで完結させてください
- 1ファイル3,000〜5,500字を目安にし、元のPDFの図表が読み取れない場合はページ画像で確認してください
- 出力先は output/stories/（元のファイル名の拡張子を .md に変えたもの）です。全PDFを順に処理し、途中で止めずに完了まで進めてください
- ファイル冒頭は見出しを重ねないでください。1行目の見出しに、元のファイル名先頭の3桁番号を「#NNN」形式で付け（例: `# #010 パスワードを固定して、巡回する攻撃` のように「#」+半角スペース+「#010」+半角スペース+物語タイトル）、試験区分・年度・問番号・テーマなどの出典情報は見出しにせずタイトルの直後の通常の行として書いてください。読み上げ時に見出しが連続したり、同じ文の見出しが重なったりしないようにしてください
- 各ファイルとも、書き終わったら文字数と禁止表現の残りを確認し、読み返して修正し、再確認してください
```

この問題（問1）の物語全文は [docs/sample/story-sc7.md](docs/sample/story-sc7.md) に載せています。物語ファイル（`output/stories/`）は、bundler.py の標準出力ではありません。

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
