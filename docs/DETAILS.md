# 詳細資料

細かい話だけを置きます。使うだけなら [README.md](../README.md) で足ります。CSV/JSONの書き方は [INPUT_FORMAT.md](INPUT_FORMAT.md)、言葉の意味は [GLOSSARY.md](GLOSSARY.md) を見てください。

## ページ範囲の決め方

問題冊子などから該当する問のページだけを抜き出します。結果は `report.csv` の `detection` 列（判定方法）と `review` 列（要確認の理由）に残ります。

| 判定 | 内容 |
| --- | --- |
| `override` | `page_overrides.json` の手動指定（最優先） |
| `text` | PDFのテキストから「問N」の見出しを見つける |
| `ocr` | 画像だけのPDFをOCRして「問N」の見出しを見つける |
| `fallback` | 見つからず冊子全体を採用（問題を消さないための代替手段） |

信頼度は `high` / `medium` / `low` / `manual`（手動）/ `none`（判定できず）のいずれかで、`low` と `none` は要確認になります。補足ルールとして、問題一覧ページの「問N」は見出し扱いしません。末尾のメモ用紙などは範囲から除きます。FEの解答例では、全問の正解表（1ページ目）を先頭に追加します。

## 年度・試験区分の対応

| CSVの表記 | 参照先 |
| --- | --- |
| `令和6年春` など | `2024r06.html` の春期セクション |
| `令和2年10月` | 2020年度の10月試験 |
| `平成23年春` | 特別試験セクション（春期は中止のため） |
| 平成20年度以前、令和5年度以降のFE/SG | 対象外としてスキップ |

年度ページからPDFが見つからない行は、スキップではなく `error` として残ります。

## `report.csv` の列

| 列 | 意味 |
| --- | --- |
| `row` | 行番号（ヘッダを除いて1始まり） |
| `status` | `ok` / `skip` / `error` |
| `reason` | スキップ・エラーの理由 |
| `kubun` / `period` / `question` / `title` | CSVの試験区分・年度期・問・タイトル |
| `output` | 出力PDFのパス |
| `pages` | 採用したページ範囲と判定（例: `3-12 (ocr/high)`） |
| `detection` | 判定方法だけをまとめた列 |
| `review` | 要確認の理由。空欄なら問題なし |

## キャッシュ

再実行を速くするための保存先です。消しても壊れません（作り直されます）。

| 保存先 | 中身 |
| --- | --- |
| `cache/html/` | 年度ページのHTML |
| `cache/pdf/` | ダウンロードしたPDF |
| `cache/ocr/` | OCR結果（PDFごとにJSON） |
| `cache/locations/` | ページ範囲の判定結果 |

`--force` はHTML/PDFの再取得だけに効きます。OCRや判定を作り直したいときは該当フォルダを削除してください。

## コマンドライン引数

全項目は `python3 bundler.py --help` でも確認できます。通常は既定値のままで構いません。

| 引数 | 既定値 | 意味 |
| --- | --- | --- |
| `--input` | `input.csv` | 入力CSV |
| `--selection` | `selection.json` | 対象行の指定 |
| `--page-overrides` | `page_overrides.json` | ページ範囲の手動修正 |
| `--all` | なし | 全行を対象にする |
| `--output-dir` | `output` | 出力先（実行時に前回生成のPDFは消えます） |
| `--cache-dir` | `cache` | HTML/PDFキャッシュ先 |
| `--ocr-cache-dir` | `cache/ocr` | OCRキャッシュ先 |
| `--location-cache-dir` | `cache/locations` | 判定キャッシュ先 |
| `--ocr-dpi` | `110` | OCR時の解像度 |
| `--jobs` | 自動（最大4） | OCRの並列数（`1` で順番に処理） |
| `--delay` | `1.5` 秒 | リクエスト間隔 |
| `--force` | なし | HTML/PDFを再取得する |
| `--no-header` | なし | ヘッダを付けない（A4化は維持） |
| `--header-font` | 自動 | ヘッダ用フォントのパス |
| `--header-band` | `14` pt | ヘッダ帯の高さ |
| `--header-size` | `8` pt | ヘッダ文字サイズ |
| `--print-margin` | `22.68` pt（8mm） | 用紙端からヘッダ帯までの距離 |

環境変数で `TESSERACT_CMD`（tesseractの場所）、`TESSDATA_PREFIX`（言語データの場所）、`BUNDLER_HEADER_FONT`（フォント固定）を指定できます。

## レイアウト

- 全ページをA4縦にそろえます（大きいページだけ縮小し、小さいページは原寸で中央に置きます）
- ヘッダは元の上部余白に重ねます。本文と重なる場合は `--no-header` を使ってください
- フォントは自動で探します（`.ttc` 形式は使えません）

## 制限

- OCRは誤読することがあります（`review` に記録されます）
- 全件の初回OCRは時間がかかります
- 新しい年度ではレイアウトが変わることがあるため、判定結果を目視で確認してください
