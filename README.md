# ipa-past-exam-bundler

IPA（情報処理推進機構）公式サイトに公開されている過去問PDFを集めて、
**「問題 → 解答例 → 採点講評」** の学習にちょうどいい順番に並べ直し、
1つのPDFにまとめるためのスクリプトです。

図や表はPDFのページをそのまま使うので崩れません。
すべてのページはA4縦にそろえ、各ページの上部に
「どの問題か」が分かるヘッダ（例: `#31 | SC | 令和6年春 | 午後 問1 | タイトル`）を付けます。

> このツールは個人の学習効率化のための**非公式ツール**です。
> IPA および書籍の出版社とは関係ありません。

言葉の意味が分からなくなったら [用語集](docs/GLOSSARY.md) を見てください
（OCR、キャッシュ、行番号、DPI など）。

---

## 全体の流れ（30秒で概要）

```text
input.csv               selection.json
（集めたい過去問の一覧）   （うち何行目を処理するか）
        \                       /
         v                     v
      bundler.py が IPA 公式サイトで該当PDFを探す
        |
        +-- 問題冊子PDF
        +-- 解答例PDF
        +-- 採点講評PDF
        |
        v
      それぞれの中から「対象の問」のページだけを切り取る
        |
        v
      「問題 → 解答例 → 採点講評」の順に結合し、A4化してヘッダを付ける
        |
        v
output/ に 個別PDF・章別PDF・全体PDF・report.csv ができる
```

詳しい仕組みは [仕組み（概要）](#仕組み概要) と
[docs/DETAILS.md](docs/DETAILS.md) に書いています。

---

## 使い方

初めての方は、下の **手順1〜4** の順に進めてください。
コマンドはすべて、このリポジトリのフォルダの中で実行する前提です。

### 準備するもの

- **Python 3.12**（このプロジェクトで動作を確認した環境です。3.10・3.11での動作は未確認です）
- 画像だけのPDFの文字を読むための
  `tesseract`（日本語データ付き。OCR 用のソフトウェア）
- インターネット接続（IPA 公式サイトからPDFを取得するため）

Python のライブラリ（追加の部品）は、手順1の `pip install` でまとめて入ります。

### 手順1. Python ライブラリと tesseract を用意する

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

- `venv`（仮想環境）とは、プロジェクト専用のPython環境をフォルダ内に作る仕組みです。
  これにより、他のプロジェクトやシステムのPythonを汚しません。
- 2行目の `source .venv/bin/activate` は、このフォルダのPython環境を
  「有効にする」ためのコマンドです。これを忘れると、入れたライブラリが
  使えないことがあります。ターミナルの行頭に `(.venv)` と表示されれば有効です。
- 仮想環境をやめたいときは `deactivate` と入力します。

`tesseract` はPythonとは別に、OS の仕組みでインストールします。
Ubuntu / Debian の例:

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-jpn
```

macOS では Homebrew が使えます:

```bash
brew install tesseract tesseract-lang
```

Windows で動かす場合の手順はこのプロジェクトでは確認していません。
仮想環境のコマンドも `Scripts\activate` など Linux/macOS と異なります。

### 手順2. 処理したい過去問を `input.csv` に書く

`input.csv.example` をコピーして `input.csv` を作り、集めたい過去問を1行ずつ書きます。

```bash
cp input.csv.example input.csv
```

- 1行目（ヘッダ）はそのままにしてください。2行目以降がデータ行です。
- 各列に何を書けるかは、初心者向けに例を多く載せた
  [`docs/INPUT_FORMAT.md`](docs/INPUT_FORMAT.md) を参照してください。
- サンプルには SC / AP / FE、午後Ⅰ・午後Ⅱ、特別試験、
  スキップされる行など、代表的なパターンを載せています。
  まずはサンプルのままで手順3まで進めて、動きを確認するのがおすすめです。

> **注意:** サンプルの `input.csv.example` は8行だけですが、
> リポジトリに入っている `selection.json` は既定で空（`rows` が空）です。
> そのまま実行しても何も処理されないため、手順3で説明する `--all` を使うか、
> `selection.json` の `rows` に処理したい行番号を書いてください。

### 手順3. 対象行を `selection.json` に書いて実行する

`selection.json` に、処理したい行番号を書きます。
行番号は**ヘッダ行を除いて1から数えます**（最初のデータ行が1行目）。

```json
{ "rows": [1, 2, 3, 5, 8] }
```

`[ ]` の中は、半角のカンマで区切って行番号を並べます（半角スペースは無くても構いません）。

> JSON の書き方に慣れていない方は、
> [INPUT_FORMAT.md の「JSONの書き方」](docs/INPUT_FORMAT.md#jsonの書き方初心者向け)
> を読んでから編集してください。`"` と `,` を少し間違えただけでもエラーになります。

準備ができたら実行します。

```bash
python3 bundler.py
```

- 既定では `selection.json` に書いた行だけを処理します。
- `selection.json` を編集せず、`input.csv` の全行を対象にする場合は `--all` を付けます。

```bash
python3 bundler.py --all
```

最初は過去問PDFの取得とOCRに時間がかかります。
取得結果とOCR結果は `cache/` に保存されるため、2回目以降はキャッシュが使われて速くなります。

### 手順4. 出力結果を確認する

`output/` に以下ができます。

| ファイル | 内容 |
| --- | --- |
| `output/records/` | 問題ごとのPDF |
| `output/bundled.pdf` | 全レコードをCSVの行順にまとめたPDF |
| `output/第N章_章タイトル.pdf` | 章ごとにまとめたPDF |
| `output/report.csv` | 各レコードの処理結果（成功／スキップ／エラー／要確認） |
| `output/run.log` | 実行ログ（画面に出た内容とほぼ同じ） |

まず `output/report.csv` を開いて、各行の `status` 列を見てください。

- `ok` … 成功。`output` 列のPDFを見てください。
- `skip` … 対象外として意図的に処理しなかった行です。`reason` 列に理由が出ます
  （例: 平成20年度以前、令和5年度以降の FE/SG）。
- `error` … 失敗した行です。`reason` 列の理由を確認してください。
  1行が失敗しても、残りの行の処理は続行されます。
- `review` 列が空でない行は「要確認」です。PDF自体は出力されていますが、
  ページ範囲の判定に自信が持てなかった行です。目視で確認してください。

#### 実行時に消えるもの・残るもの

実行するたびに、処理を始める前に前回生成されたPDFが削除されます。

- 消える: `output/records/` 内のPDF、`output/bundled.pdf`、章別PDF
  （`output/第*.pdf`）。旧形式で `output/` 直下に置かれた個別PDF（`NNN_*.pdf`）も同様です。
- そのため、対象行を変えて再実行しても、古い章別PDFが残って混ざることはありません。
  逆に、前回のPDFを残しておきたい場合は、実行前にコピーするか、
  別の `--output-dir` を指定してください。
- 残る: スクリプトが生成しないファイル（例: `output/` 直下に置いたメモ用のPDFや他のサブディレクトリ）。
  ただし「第」から始まるPDFは章別PDFとして削除されるため、出力ディレクトリ直下には置かないでください。
- `run.log` は実行開始時に上書きされ、`report.csv` は実行の最後に上書きされます。
  処理の途中で異常終了した場合は、古い `report.csv` が残ることがあります。
- 取得・OCRなどのキャッシュ（`cache/`）は出力ディレクトリの外にあるため削除されず、
  次回実行でも再利用されます。キャッシュを空にしたいときは `cache/` フォルダを
  削除してください（`--force` はHTML/PDFの再取得だけに効きます。詳細は
  [DETAILS.md](docs/DETAILS.md) を参照）。

すべてのPDFはA4縦で、上部に `#行番号 | 試験区分 | 出題年度期 | 問 | タイトル` のヘッダが付きます。
ヘッダを付けずに出力したいときは `--no-header` を使ってください（A4化は維持されます）。

---

## 判定が外れたときの修正

出力を見てページ範囲がおかしい場合にだけ `page_overrides.json` で範囲を指定します。
キーは行番号、値はセクション（`qs` = 問題冊子、`ans` = 解答例、`cmnt` = 採点講評）とページ範囲です。
略語の意味は [用語集](docs/GLOSSARY.md) にまとめています。

```json
{
  "31": { "qs": "3-12" },
  "88": { "qs": "12-21" }
}
```

- ページ範囲は `3-12` のように「開始ページ-終了ページ」で書きます。1始まりです。
- 問題冊子だけを直したいときは `"31": "3-12"` のような短い書き方も使えます（`qs` の指定として扱われます）。
- 詳細は [`docs/INPUT_FORMAT.md`](docs/INPUT_FORMAT.md) と
  [`docs/DETAILS.md`](docs/DETAILS.md) を参照してください。

---

## 困ったとき（トラブルシューティング）

よくある症状と対処法です。まず `output/run.log` と `output/report.csv` の
該当行の `reason` を見てください。原因のほとんどはそこに書かれています。

| 症状 | よくある原因と対処 |
| --- | --- |
| `ModuleNotFoundError: No module named 'pypdf'` などで止まる | 仮想環境が有効になっていないか、ライブラリを入れていません。手順1で `source .venv/bin/activate` 後に `pip install -r requirements.txt` を実行し直してください。 |
| `input.csv が見つからない` 系のエラー | 手順2のファイルコピーができていません。`input.csv.example` をコピーして `input.csv` という名前にしてください（`.example` を付けたままでは動きません）。 |
| JSON のエラー（`json.decoder.JSONDecodeError` など） | `selection.json` / `page_overrides.json` の書き間違いです。`"` と `,` の位置、余分なカンマ、閉じ忘れた `{}` を確認してください。[INPUT_FORMAT.md](docs/INPUT_FORMAT.md) のJSONの説明が助けになります。 |
| `tesseract が利用できず OCR 不可` と出る | `tesseract` がインストールされていないか、PATH（コマンドを探す場所）にありません。手順1のインストールをやり直し、ターミナルで `tesseract --version` が成功するか確認してください。 |
| 処理対象が0件で終わる | `selection.json` の `rows` が空か、行番号が実在しない行を指している可能性があります。`rows` に処理したい行番号を書き（既定は空です）、サンプルで試すときは `--all` を使うか、行番号を `input.csv` の行数に合わせて書き換えてください。 |
| `status` が `skip` になる | 仕様です。平成20年度以前や令和5年度以降の FE/SG など、IPA 公式サイトに掲載がない行はスキップされます。理由は `reason` 列にあります。 |
| `status` が `error` になる | 多くは試験区分コードの間違いか、IPAサイトのPDFリンクが見つからないケースです。`試験区分`・`出題年度期`・`問` の表記が [INPUT_FORMAT.md](docs/INPUT_FORMAT.md) の例と合っているか確認してください。 |
| ページ範囲が明らかにずれている / `review` に要確認と出る | 自動判定（OCRなど）が外れた可能性があります。`page_overrides.json` で正しい範囲を指定してください（上の「判定が外れたときの修正」参照）。 |
| ヘッダが本文や図表に重なる | ヘッダは元PDFの上部余白に重ねる前提です。本文に近いPDFでは重なることがあります。`--no-header` でヘッダなし出力もできます（A4化は維持）。 |
| 2回目の実行が速すぎる / 古いPDFが使われている気がする | `cache/` のキャッシュが再利用されています。再取得したい場合は `--force`（HTML/PDFのみ）を使うか、`cache/` を削除してください。 |
| 前回作ったPDFが消えている | 仕様です。実行開始時に前回生成PDFが削除されます。残したいPDFは実行前にコピーするか、別の `--output-dir` を使ってください。 |

使えるオプションの一覧は `python3 bundler.py --help` で確認できます。
オプションの詳細な意味や既定値は [DETAILS.md](docs/DETAILS.md) に表でまとめています。

---

## 仕組み（概要）

1. CSVの年度・試験区分・問から、IPA公式の年度ページを特定します。
2. そのページから問題冊子・解答例・採点講評のPDFリンクを探します。
3. 問題冊子・解答例・採点講評それぞれの中から、該当する問のページ範囲を見つけます。
   文字が読めるPDFはテキストから、画像だけのPDFはOCRから判定します。
4. 「問題 → 解答例 → 採点講評」の順にページを結合し、A4に整えてヘッダを付けて出力します。

取得したファイルと判定結果は `cache/` に保存され、再実行時に再利用します。
サーバーに負荷をかけないよう、リクエストの間隔も空けています。

判定に自信がない場合は、問題を消さずにそのまま出力し、`report.csv` に「要確認」と記録します。

ページ範囲の判定ルール、年度表記の変換、キャッシュの中身など細かい話は
[`docs/DETAILS.md`](docs/DETAILS.md) にまとめています。

---

## 対象外・制限

- 平成20年度以前、および令和5年度以降の FE / SG（CBT移行で別サイト公開）は対象外です（スキップされます）。
- 令和2年10月試験や平成23年の特別試験など、特殊な年度にも対応しています（[詳細](docs/DETAILS.md)）。
- OCRは文字を誤読することがあります。必要なら `page_overrides.json` で修正してください。
- 個人の学習効率化のための**非公式ツール**です。
- 過去問一覧（`input.csv`）や生成したPDFはリポジトリに含めていません。
  `input.csv.example` を参考に用意してください。

---

## コードの構成と読み方

起動用の `bundler.py` だけがリポジトリ直下にあり、実装は `ipa_bundler/` にまとまっています。

| ファイル | 役割 |
| --- | --- |
| `bundler.py` | 起動用（`ipa_bundler.cli.main` を呼び出すだけ） |
| `ipa_bundler/cli.py` | コマンドライン引数と全体の流れ |
| `ipa_bundler/ipa_site.py` | 年度・問の解釈とPDFリンク探し |
| `ipa_bundler/fetcher.py` | ダウンロードとキャッシュ |
| `ipa_bundler/locator.py` | 問題・解答例・採点講評それぞれのページ範囲の判定 |
| `ipa_bundler/ocr.py` | 画像PDFのOCR |
| `ipa_bundler/header.py` | ヘッダ文字と描画 |
| `ipa_bundler/layout.py` | A4へのレイアウト |
| `ipa_bundler/outputs.py` | 成果物とレポートの書き出し |
| `ipa_bundler/errors.py` | 例外型（エラーやスキップの通知に使う型） |

コードを初めて読むときのおすすめ順:

1. `bundler.py`（15行。入口が分かります）
2. `ipa_bundler/cli.py` の `main` 関数（全体の処理順が分かります）
3. `ipa_bundler/ipa_site.py`（CSVの表記をどう解釈するか）
4. `ipa_bundler/fetcher.py`（ダウンロードとキャッシュ）
5. `ipa_bundler/locator.py` と `ipa_bundler/ocr.py`（ページ判定の中心部分）
6. `ipa_bundler/layout.py`、`ipa_bundler/header.py`、`ipa_bundler/outputs.py`（出力まわり）

各ファイルの先頭には「このファイルは何をするか」を書いた説明文（docstring）があり、
関数にも「何を受け取って何を返すか」を書いています。
略語（`qs` / `ans` / `cmnt` / `bu` など）は [用語集](docs/GLOSSARY.md) を参照してください。

判定ルールの詳細・設定項目の全一覧・検証記録は [`docs/DETAILS.md`](docs/DETAILS.md) にまとめています。
CSV の書き方は [`docs/INPUT_FORMAT.md`](docs/INPUT_FORMAT.md) を見てください。

### テストの実行

コードを修正したときは、テストで壊れていないか確認できます。

```bash
pip install -r requirements.txt
python3 -m unittest discover -s tests -v
```

ネットワーク接続と `tesseract` は不要です（テストは標準ライブラリの `unittest` で書かれています）。
年度表記の解釈、CSV/JSON読み込み、ページ範囲の解析、ファイル名、A4化など、
ダウンロードなしで検証できる部分を固定しています。
テストで使う「モック」（偽物の部品）という言葉は [用語集](docs/GLOSSARY.md) を参照してください。
