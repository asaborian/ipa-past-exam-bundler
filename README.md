# ipa-past-exam-bundler

CSVファイルに記載された過去問リストをもとに、IPA公式サイトから該当の過去問題・解答例・採点講評を取得し、学習しやすい順（過去問題 → 解答例 → 採点講評）へ再構成して出力するためのスクリプトです。
アイテックの『情報処理安全確保支援士「専門知識＋科目B」の重点対策』などで学習している方向けの用途を想定しています。

## 注意事項
- 本リポジトリは個人の学習効率化のために作成した**非公式ツール**であり、IPA（独立行政法人 情報処理推進機構）および株式会社アイテックとは一切関係ありません。
- 書籍に掲載されている過去問一覧データやスキャンデータ、生成された成果物はリポジトリに含めていません。`input.csv.example` を参考に、各自で `input.csv` を用意してご利用ください。
- 平成20年度以前の問題はIPA公式サイトに掲載されていないため、本ツールの対象外としています。

---

## 1. 設計方針

| 関心 | 方針 |
| --- | --- |
| 年度ページの特定 | `出題年度期` を西暦+元号の slug に変換（例: 令和6年 → `2024r06`）し、`https://www.ipa.go.jp/shiken/mondai-kaiotu/{slug}.html` を取得。 |
| リンク解析 | `requests` + `BeautifulSoup` で、期（春期/秋期/10月）→ 試験区分（`h4` の `（SC）` 等）→ 午後種別（`dt`: 午後/午後Ⅰ/午後Ⅱ）の順に絞り込み、問題冊子・解答例・採点講評の PDF リンクを取得。 |
| キャッシュ | URL の SHA256 をキーに `cache/html/`, `cache/pdf/` へ保存。2回目以降は通信せず再利用（`--force` で再取得）。 |
| サーバー配慮 | リクエスト間隔を `--delay`（既定 1.5 秒）で制御。失敗時は最大3回バックオフ再試行、404 は即スキップ。 |
| **ページ範囲の特定** | 下記「判定の優先順位」を参照。`locator.py`（判定）と `ocr.py`（画像PDFのOCR）に分割。 |
| 図表の保持 | PDF の**元ページをそのまま結合**するので、図・表・数式は崩れません（テキスト抽出して再描画しない）。 |
| 最終結合 | `pypdf` で 1レコードずつ「過去問題 → 解答例 → 採点講評」の順に結合し、各セクションにブックマークを付与。最後に CSV 行順で `bundled.pdf` へ結合。 |
| 印刷レイアウト | `bundled.pdf` の**全ページを A4 縦に正規化**。元 PDF のサイズ混在・`/Rotate` を畳み込み、**元コンテンツは縮小せず原寸のまま A4 中央へ配置**する（A4 より大きなページのみ縮小）。ヘッダは用紙端から 8mm 内側の上部帯（高さ 14pt）として**元PDFの上部余白に重ねる**だけなので、本文・図表の文字サイズは変わらない。 |
| 確認用ヘッダ | `reportlab` で日本語TTFを埋め込み、上部帯に `#行番号 | 試験区分 | 出題年度期 | 問 | タイトル` を描画。長いタイトルは `…` で省略。種別表記は省略。個別PDF・章別PDF・全体PDFのすべてに適用（`--no-header` でヘッダのみ無効化、A4 化は維持）。 |
| 対象外 | 平成20年度以前、令和5年度以降の FE/SG（CBT移行）、ページ/PDF 未検出はスキップし、理由を記録。 |

### 判定の優先順位（`method` として `report.csv` に記録）

1. **`override`** … `page_overrides.json` に手動指定があれば最優先。信頼度 `manual`。
2. **`text`** … `pypdf` でテキスト層を抽出し、独立した行の `問N` を開始見出しとして検出。開始ページから次の問の直前（無ければ末尾）までを採用。信頼度 `high`。
3. **`ocr`** … テキスト層が無い／対象が見つからない場合、各ページを `pypdfium2`（無ければ `pdftoppm`）で画像化し、ローカル `tesseract -l jpn --psm 6` でページ先頭付近の `問N` を検出。OCR は「問」を「間」と誤認し得るため両方を許容し、文字・位置・他問の検出状況から信頼度を `high` / `medium` / `low` に分類。`low` は「要確認」として記録するが、**勝手にスキップせず検出範囲を出力**する。
   - 自動判定した範囲の末尾が「メモ用紙」または「試験の注意書き」（退室・監督・机上・答案用紙など）だった場合は、そのページを除外する。`report.csv` の `pages` に `(末尾N頁除外)` と記録する。手動オーバーライド時は除外しない。
   - 解答例で p1 に「正解」表（FE の午後解答例）がある場合は、出題趣旨ページに加えて**正解表ページを先頭に追加**する（`pages` に `+正解表p1` と記録）。出題趣旨だけでは正解が分からないため。
4. **`fallback`** … OCR 不可・問N 未検出の場合は**冊子全体**を採用し、信頼度 `none` と要確認理由を記録（問題を消さない）。

OCR テキストは PDF 内容ハッシュで `cache/ocr/{hash}.json` にキャッシュし、再実行時に再 OCR しない。

使用ライブラリ: `requests`, `beautifulsoup4`, `pypdf`, `pypdfium2`, `pillow`, `reportlab`（`requirements.txt`）。OCR エンジンは外部の `tesseract-ocr` + `tesseract-ocr-jpn` が必要です。

## コード構成（レビュー用早見表）

### 処理の流れ

```
input.csv
  → bundler.py（ルートのエントリ）
      → ipa_bundler/cli.py（CLI・行ごとの進行）
          → ipa_site.py（年度/問の解釈・PDFリンク特定）
          → fetcher.py（キャッシュ付き取得）
          → locator.py（問のページ範囲を判定）
              → ocr.py（画像PDFのOCR。必要なときだけ）
          → header.py / layout.py（ヘッダ描画・A4化）
          → outputs.py（個別PDF・章別PDF・全体PDF・report.csv）
```

ルート直下に置くのは `bundler.py`（起動用）と設定・ドキュメントだけで、実装はすべて `ipa_bundler/` パッケージに入っています。`python3 bundler.py` で起動します。

### ファイルと責務

| ファイル | 担当 | 担当しないこと |
| --- | --- | --- |
| `bundler.py` | エントリポイント（`ipa_bundler.cli.main` を呼ぶだけ） | 実処理 |
| `ipa_bundler/cli.py` | CLI引数、CSV読み込み、行ごとの処理、レコードPDFの生成 | Web取得の詳細、ページ範囲判定の詳細 |
| `ipa_bundler/ipa_site.py` | 年度表記→年度ページslug、FE/SGの対象外判定、PDFリンク解析 | CSVの `問` 列の解釈（→ `cli.py`） |
| `ipa_bundler/fetcher.py` | HTTP取得、ローカルキャッシュ、間隔制御・再試行 | 取得したPDFの内容解析 |
| `ipa_bundler/locator.py` | 該当問の開始〜終了ページ判定、末尾除外、正解表追加、判定キャッシュ | OCRエンジンの実装（→ `ocr.py`）、描画 |
| `ipa_bundler/ocr.py` | ページ描画とtesseract実行、OCRテキストのキャッシュ | どの問を探すかの判断 |
| `ipa_bundler/header.py` | ヘッダ文字列の生成、日本語フォント選択、上部帯オーバーレイ | ページサイズ・回転の正規化（→ `layout.py`） |
| `ipa_bundler/layout.py` | 全ページのA4化、回転の正規化、ヘッダのマージ | ヘッダ文字の内容 |
| `ipa_bundler/outputs.py` | ファイル名生成、`Result`、PDF書き出し、`report.csv` | ログ設定（→ `cli.py`） |
| `ipa_bundler/errors.py` | `SkipRecord` / `FetchError` | — |

`selection.json` は対象行、`page_overrides.json` は自動判定の例外補正です。両方ともCSV行番号（1始まり）をキーにします。

※ 一時的に置いていた `page_locator.py`（互換ファサード）は、どのコードからも import されなかったため削除済みです。

ヘッダフォントは日本語 TTF を探索して自動選択します（既定: `/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf`）。Noto Sans CJK の `.ttc` は CFF ベースのため `reportlab` の TTFont では扱えない点に注意してください。TTF が見つからない場合は CID フォント `HeiseiKakuGo-W5` にフォールバックします。`--header-font` または環境変数 `BUNDLER_HEADER_FONT` で明示指定も可能です。

出力形式:
- `output/records/NNN_区分_年度_午後_問N.pdf` … レコード単位の再構成 PDF（個別ファイルは `records/` に集約。結合PDFと同じく全ページ A4・ヘッダ付き。旧方式で直下に残った個別PDFは実行時に削除）
- `output/bundled.pdf` … 全レコードを CSV 行順に結合した PDF（全ページ A4 縦、上部に確認用ヘッダ付き）
- `output/第N章_章タイトル.pdf` … 章単位の結合 PDF（CSV の `章` / `章タイトル` を使用。章の出現順に生成）
- `output/report.csv` … `status` / `reason` / `output`（`records/...` の相対パス）/ `pages`（採用ページと判定）/ `detection`（判定 method+信頼度）/ `review`（要確認理由）
- `output/run.log` … 実行ログ（要確認件数も出力）

`cache/`, `output/`, `*.pdf`, `.venv/` は `.gitignore` 済みです。

---

## 2. 実行方法

```bash
cd ipa-past-exam-bundler
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# OCR エンジン（例: Ubuntu）
sudo apt-get install tesseract-ocr tesseract-ocr-jpn

python3 bundler.py
```

`tesseract` が PATH に無い場合は環境変数で指定できます。

```bash
export TESSERACT_CMD=/path/to/tesseract
export TESSDATA_PREFIX=/path/to/tessdata
```

`TESSERACT_CMD` が無い／実行できない場合は `fallback`（冊子全体＋要確認記録）で動作します。

主なオプション:

```bash
python3 bundler.py --delay 2.0          # リクエスト間隔を変更
python3 bundler.py --force               # HTML/PDF キャッシュを無視して再取得
python3 bundler.py --ocr-dpi 150         # OCR 解像度を変更（既定 110）
python3 bundler.py --ocr-cache-dir cache/ocr
python3 bundler.py --page-overrides page_overrides.json
python3 bundler.py --no-header           # 確認用ヘッダを挿入しない（本番出力用）
python3 bundler.py --header-font /path/to/japanese.ttf
python3 bundler.py --header-band 24 --header-size 9
python3 bundler.py --print-margin 28.35 --header-band 18  # ヘッダ帯を上端10mm・高さ18ptに変更（既定 8mm/14pt）
python3 bundler.py --all                 # 全行対象（実験用・取得量に注意）
```

`selection.json` はデータ行番号（ヘッダを除く 1 始まり）を指定します。処理順と結合順は常に CSV の行順です。

```json
{ "rows": [17, 18, 31, 35, 88, 108] }
```

自動判定が外れた場合のみ `page_overrides.json` で上書きします（1 ページ以上、カンマ区切り・範囲指定可）。

```json
{
  "31": { "qs": "3-12" },
  "88": { "qs": "12-21", "ans": "2" }
}
```

短縮形 `{"31": "3-12"}` は問題冊子（`qs`）への指定として扱われます。

### プロトタイプ対象と実測結果（6件）

| 行 | 区分 | 年度期 | 問 | 問題冊子の採用ページ | 判定 | 解答例/採点講評 |
| --- | --- | --- | --- | --- | --- | --- |
| 17 | SC | 令和3年秋 | 午後Ⅱ 問1 | 2-13 (12ページ) | `ocr/high` | 各 `text/high` |
| 18 | SC | 令和4年春 | 午後Ⅰ 問3 | 14-18 (5ページ、末尾2頁除外) | `ocr/high` | 各 `text/high` |
| 31 | SC | 令和6年春 | 午後 問1 | 3-12 (10ページ) | `ocr/high` | 各 `text/high` |
| 35 | AP | 令和5年秋 | 午後 問1 | 4-7 (4ページ) | `ocr/high` | 各 `text/high` |
| 88 | SC | 令和6年秋 | 午後 問2 | 12-21 (10ページ) | `ocr/low`（要確認） | 各 `text/high` |
| 108 | SV | 平成19年春 | 午後Ⅰ 問1 | — | skip（平成20年以前） | — |

- 行88 は OCR が見出しを「間2」と誤認したため信頼度 `low` で要確認ですが、ページ範囲自体は次の問の開始（p22）の直前まで取得できています。
- 行18 の問3 は午後Ⅰの最終問題（解答例は問1〜問3のみ）。従来は冊子末尾の p19「メモ用紙」と p20「試験の注意書き」まで含まれていましたが、末尾ページ判定により除外し、14-18（実際の設問まで）になりました。
- IPA の問題冊子 PDF は調査した範囲で全て画像PDF（テキスト層なし）だったため、`text` 判定はテキスト層のある解答例・採点講評で検証しています。

### 確認ポイント

1. `output/report.csv` の `status` が 5件 `ok`、1件 `skip`、`error` 0件であること。
2. `detection` 列に `過去問題=ocr(...)` / `解答例=text(high)` / `採点講評=text(high)` が記録されていること。
3. `review` 列の要確認が行88 の1件のみで、`run.log` の「要確認: 1件」と一致すること。
4. 各レコード PDF の 1 ページ目が対象の問で始まり、次の問が含まれていないこと（例: 行31 は冊子 p3 の「問1 APIセキュリティ…」から開始し、p13 の問2 は含まれていません）。
5. `bundled.pdf` が 51ページ（14+7+12+6+12）で、CSV 行順（17→18→31→35→88）になっていること。行18 の末尾が「設問3」で終わり、メモ用紙・注意書きが含まれていないこと。
6. 2回目実行が「OCRキャッシュ利用」になり、再 OCR・再取得が発生しないこと（実測 約7秒）。
7. `bundled.pdf` の全51ページ上部に淡いグレーの帯とヘッダがあり、`pdftotext` の1行目に `#17 | SC | 令和3年秋 | …` のように日本語で抽出できること（文字化けなし）。
8. 元々 `/Rotate 180` の行17 のページ（bundled 1ページ目）でもヘッダが上向きに正しく表示され、図表と重ならないこと。
9. 長いタイトルは末尾が `…` で省略され、帯の幅を超えないこと。`--no-header` を付けるとヘッダも帯も無くなるが、全ページ A4 は維持されること。
10. `pdfinfo` または `pypdf` で全51ページの MediaBox が `595.28 x 841.89 pt`（A4縦）、`/Rotate` が 0 であること。ヘッダ帯は用紙端から約 8mm の位置にあり、元PDFの上部余白（解答・講評は 18.5mm、問題冊子は中央寄せで 39mm 以上）に収まるため本文と重ならないこと。
11. `output/records/` に5つの個別PDF、output 直下に `bundled.pdf` と3つの章別PDF（`第1章_認証とアクセスコントロール.pdf` 33ページ / `第2章_PKI.pdf` 6ページ / `第5章_電子メールのセキュリティ.pdf` 12ページ）があること。章別PDFも全ページ A4・ヘッダ付きで、先頭/末尾のヘッダがその章のレコードに対応していること。

### 文字サイズについて

旧方式ではヘッダ帯と余白のためにコンテンツを縦方向へ圧縮し、A4 元の解答例・採点講評は **0.895 倍（−10.5%）**、問題冊子は 1.033 倍になっていました。現在は**縮小なし（1.000 倍）**で、問題冊子は原寸のまま A4 中央に配置、解答・講評も原寸です。実測で上部余白が十分あることを確認済みですが、他の年度で見出しが上端に近い場合は `--print-margin` / `--header-band` で帯の位置を調整してください。

---

## 3. 制限事項と次のステップ

- OCR は見出しの文字を誤認することがあります（「問」→「間」）。誤認時は `ocr/low` として要確認にしますが範囲は出力するので、必要なら `page_overrides.json` で補正してください。
- 令和5年度以降の FE/SG は CBT 移行により別サイト公開のため対象外です。
- 令和2年10月試験は期フラグ `o` として簡易対応しています。
- **平成23年春**は春期が中止となりIPAが「特別試験」として実施したため、`2011h23.html` の**特別試験**セクションにマップして取得します（CSVの問番号・タイトルは特別試験の内容と一致することを確認済み）。秋期とは問題が異なります。
- OCR は「問」を「間／癌」、「1」を「]／l」と誤読することがあり、見出し検出側でこれらの誤読を許容しています。誤読を含む見出しは信頼度 `low` として要確認に記録します。
- 全件（190行）への拡張は `--all` で可能です。初回は画像PDFのOCRに時間がかかりますが、OCR結果は `cache/ocr/`、ページ範囲の判定結果は `cache/locations/` に保存され、2回目以降は再計算しません。テキスト抽出は `pdftotext`（poppler）を優先し、無い場合は `pypdf` にフォールバックします。
- OCR の並列化（同時実行数上限付き）と、問の開始ページだけを探して早期終了する最適化は今後の課題です。
