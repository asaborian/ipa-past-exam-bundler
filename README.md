# ipa-past-exam-bundler

IPA公式サイトの過去問PDFを集め、「問題 → 解答例 → 採点講評」の順に並べて1つのPDFにするツールです。ページはA4縦にそろえ、上部に問題名のヘッダを付けます。

> 非公式ツールです。IPAとは関係ありません。

## 準備するもの

- Python 3.12（動作確認済み。3.10・3.11は未確認）
- `tesseract`（画像PDFの文字を読むソフト。日本語データ付き）
- インターネット接続

## 手順1 インストール（初回のみ）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
sudo apt-get install tesseract-ocr tesseract-ocr-jpn   # Ubuntu/Debianの場合
# macOS: brew install tesseract tesseract-lang
```

Windowsでは未確認です。`(.venv)` と表示されれば仮想環境は有効です（終了は `deactivate`）。

## 手順2 過去問の一覧を作る

```bash
cp input.csv.example input.csv
```

`input.csv` に集めたい過去問を1行ずつ書きます。1行目（ヘッダ）は変えません。各列の書き方は [docs/INPUT_FORMAT.md](docs/INPUT_FORMAT.md) を見てください。サンプルは8行あり、7・8行目は対象外（スキップ）として入れてあります。

## 手順3 行を選んで実行する

`selection.json` の `rows` に処理したい行番号を書きます（ヘッダを除いて1から数えます）。

```json
{ "rows": [1, 2, 3] }
```

数字は半角カンマで区切ります。既定では `rows` が空なので、書き換えないと何も処理されません。全行処理するなら `--all` を付けてください。書き方の詳細は [INPUT_FORMAT.md の「JSONの書き方」](docs/INPUT_FORMAT.md#jsonの書き方初心者向け) を参照。

```bash
python3 bundler.py          # rows の行だけ処理
python3 bundler.py --all    # 全行処理
```

初回はダウンロードとOCRで時間がかかります。2回目以降は `cache/` が効いて速くなります。

## 手順4 出力を確認する

`output/` に、問題ごとのPDF、`bundled.pdf`（全体）、章別PDF、`report.csv`（結果表）ができます。

`report.csv` の `status`：`ok` 成功 / `skip` 対象外 / `error` 失敗（理由は `reason` 列）。`review` 列に文字が入った行は要確認です。PDFは出ていますが、ページ範囲を目視で確認してください。

実行するたびに前回の生成PDFは消えます。残したいPDFは先にコピーしてください。

## 困ったとき

まず `output/run.log` と `report.csv` の `reason` を見てください。

| 症状 | 対処 |
| --- | --- |
| `ModuleNotFoundError: pypdf` など | 手順1をやり直し（`(.venv)` 表示を確認） |
| `input.csv が見つからない` | `cp input.csv.example input.csv` を実行 |
| JSONエラー | `"` の閉じ忘れ、余分なカンマ、末尾カンマを確認 |
| 対象0件で終わる | `rows` が空です。行番号を書くか `--all` を付けてください |
| `tesseract が利用できず` | 手順1でインストールし直し。`tesseract --version` で確認 |
| ページ範囲がずれている | `page_overrides.json` で範囲を指定（下記） |

オプション一覧は `python3 bundler.py --help`、既定値は [docs/DETAILS.md](docs/DETAILS.md) にあります。

## ページ範囲を直す

判定が外れた行だけ、`page_overrides.json` に正しい範囲を書きます。

```json
{ "31": { "qs": "3-12" } }
```

`qs` = 問題冊子、`ans` = 解答例、`cmnt` = 採点講評。範囲は1始まりで「開始-終了」です。

## 対象外・制限

- 平成20年度以前、令和5年度以降のFE/SG（CBT移行）はスキップされます
- 午前問題は対象外です
- OCRは誤読することがあります

## 開発者向け

実装は `ipa_bundler/`、入口は `bundler.py` です。テスト実行：

```bash
python3 -m unittest discover -s tests -v
```

ネットワークと `tesseract` は不要です。言葉の意味は [docs/GLOSSARY.md](docs/GLOSSARY.md) を参照。
