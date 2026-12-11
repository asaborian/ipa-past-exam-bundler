# ipa-past-exam-bundler

IPA公式サイトに公開されている過去問を、CSVに書いた一覧に従って集め、
**「問題 → 解答例 → 採点講評」** の順に学習用PDFへまとめるスクリプトです。

図や表はPDFのページをそのまま使うので崩れません。出力はA4縦で、各ページの上部に
「どの問題か」が分かるヘッダが付きます。

## 注意事項

- 個人の学習効率化のための**非公式ツール**です。IPAおよび書籍の出版社とは関係ありません。
- 過去問一覧（`input.csv`）や生成したPDFはリポジトリに含めていません。`input.csv.example` を参考に用意してください。
- 平成20年度以前の問題はIPA公式サイトに掲載がないため対象外です。

---

## 使い方

### 1. 準備

Python 3 と、画像PDFの文字を読むための `tesseract`（日本語データ付き）が必要です。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Ubuntu の場合
sudo apt-get install tesseract-ocr tesseract-ocr-jpn
```

`input.csv.example` をコピーして `input.csv` を作り、対象の行を書いてください。
サンプルには SC / AP / FE や午後Ⅰ・午後Ⅱ、特別試験、スキップされる行など複数のパターンを載せています。
各列にどんな値を書けるかは [`docs/INPUT_FORMAT.md`](docs/INPUT_FORMAT.md) を参照してください。

次に `selection.json` に、処理したい行番号（ヘッダを除く1始まり）を書きます。
最初から例が入っていますが、自分の `input.csv` に合わせて書き換えてください。

```json
{ "rows": [1, 2, 3, 5, 8] }
```

全行を対象にする場合は、このファイルを触らずに `--all` を使っても構いません。

### 2. 実行

```bash
python3 bundler.py
```

**既定では `selection.json` に書いた行だけを処理します。** 対象を増やしたい場合は準備の手順で `selection.json` を編集してください。

最初は過去問PDFの取得とOCRに時間がかかります。2回目以降はローカルキャッシュを使うため高速です。

`selection.json` を編集せず全行を対象にする場合は `--all` を付けます。

```bash
python3 bundler.py --all
```

### 3. 出力

`output/` に以下ができます。

| ファイル | 内容 |
| --- | --- |
| `output/records/` | 問題ごとのPDF |
| `output/bundled.pdf` | 全レコードをCSVの行順にまとめたPDF |
| `output/第N章_章タイトル.pdf` | 章ごとにまとめたPDF |
| `output/report.csv` | 各レコードの処理結果（成功／スキップ／要確認） |
| `output/run.log` | 実行ログ |

すべてのPDFはA4縦で、上部に `#行番号 | 試験区分 | 出題年度期 | 問 | タイトル` のヘッダが付きます。
ヘッダを付けずに出力したいときは `--no-header` を使ってください（A4化は維持されます）。

---

## 判定が外れたときの修正

出力を見てページ範囲がおかしい場合にだけ `page_overrides.json` で範囲を指定します。
（`selection.json` の対象行の指定は「使い方 → 準備」を参照してください。）
キーは行番号、値はセクション（`qs` = 問題、`ans` = 解答例、`cmnt` = 採点講評）とページ範囲です。

```json
{
  "31": { "qs": "3-12" },
  "88": { "qs": "12-21" }
}
```

詳細や使えるオプションは [`docs/DETAILS.md`](docs/DETAILS.md) を参照してください。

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

---

## 対象外・制限

- 平成20年度以前、および令和5年度以降の FE / SG（CBT移行で別サイト公開）は対象外です。
- 令和2年10月試験や平成23年の特別試験など、特殊な年度にも対応しています（[詳細](docs/DETAILS.md)）。
- OCRは文字を誤読することがあります。必要なら `page_overrides.json` で修正してください。

---

## コードの構成

起動用の `bundler.py` だけがリポジトリ直下にあり、実装は `ipa_bundler/` にまとまっています。

| ファイル | 役割 |
| --- | --- |
| `bundler.py` | 起動用 |
| `ipa_bundler/cli.py` | コマンドライン引数と全体の流れ |
| `ipa_bundler/ipa_site.py` | 年度・問の解釈とPDFリンク探し |
| `ipa_bundler/fetcher.py` | ダウンロードとキャッシュ |
| `ipa_bundler/locator.py` | 問題・解答例・採点講評それぞれのページ範囲の判定 |
| `ipa_bundler/ocr.py` | 画像PDFのOCR |
| `ipa_bundler/header.py` | ヘッダ文字と描画 |
| `ipa_bundler/layout.py` | A4へのレイアウト |
| `ipa_bundler/outputs.py` | 成果物とレポートの書き出し |
| `ipa_bundler/errors.py` | 例外型 |

判定ルールの詳細・設定項目の全一覧・検証記録は [`docs/DETAILS.md`](docs/DETAILS.md) にまとめています。
