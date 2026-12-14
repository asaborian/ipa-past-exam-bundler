"""IPA公式サイトの過去問PDFを取得し、問題→解答例→採点講評の順にまとめて学習用PDFを作ります。詳細は README.md を参照してください。

コマンドラインの入口と、全体の処理の流れを束ねる部品です。IPA 公式の過去問ページから問題冊子・解答例・採点講評を取得し、学習用の順番（問題 → 解答例 → 採点講評）に並べ直してPDFで出力します。

使い方:
    python3 -m pip install -r requirements.txt
    python3 bundler.py --input input.csv --selection selection.json

このファイルの読み方:

- `main` 関数が全体の司令塔です。設定を読み込み、1行ずつ処理し、
  最後に結合PDFと `report.csv` を書きます。
- `build_record_pdf` は「1行分（1つの過去問）」を1つのPDFにする仕事です。
- それ以外の関数は、CSV/JSONの読み込み、オプション定義、後片付けなどの
  小さな手伝いです。

初心者の方は README.md から読むのがおすすめです。
オプションや判定ルールの詳細は docs/DETAILS.md を参照してください。
"""

from __future__ import annotations

# 標準ライブラリ（Pythonに最初から入っている部品）
import argparse
import csv
import json
import logging
import os
import re
import sys
import unicodedata
from pathlib import Path

# 外部ライブラリ（requirements.txt で入れる部品）。PDFの読み書きに使います。
from pypdf import PdfReader, PdfWriter

# このプロジェクト内部の部品（同じフォルダの仲間たち）
from .errors import FetchError, SkipRecord
from .fetcher import Fetcher
from .header import HeaderSpec, find_font
from .ipa_site import check_cbt_move, find_pdf_urls, parse_period
from .layout import apply_print_layout
from .locator import locate_question
from .outputs import (
    Result,
    chapter_filename,
    finalize_bundle,
    safe_filename,
    write_report,
)


def build_record_pdf(
    row: int,
    record: dict[str, str],
    bu: str,
    qnum: int,
    pdf_paths: dict[str, Path],
    overrides: dict[str, str],
    output_dir: Path,
    logger: logging.Logger,
    ocr_cache_dir: Path,
    ocr_dpi: int,
    font: str,
    band: float,
    size: float,
    margin: float,
    location_cache_dir: Path,
    jobs: int = 1,
) -> tuple[Path, str, str, str, PdfWriter]:
    """1レコード分（CSVの1行＝過去問1件）のPDFを「問題 → 解答例 → 採点講評」の順に作る。

    レイアウト適用（A4化とヘッダ付け）・ファイル書き出しをここで1回だけ行い、
    全体PDFや章別PDFに再利用できるよう、作成途中の `PdfWriter` も返します。
    これにより、ファイルを読み直したりレイアウトを二重にかけたりしません。

    Args:
        row: CSV の行番号（ヘッダを除いて1始まり）。
        record: CSV の1行分のデータ（列名 -> 値）。
        bu: 「午後Ⅰ」「午後」などの区分部分。
        qnum: 問番号（例: 3 は「問3」）。
        pdf_paths: 種類 -> PDFファイルパスの対応。
                   キーは `"qs"`（問題冊子）/ `"ans"`（解答例）/ `"cmnt"`（採点講評）。
        overrides: この行への手動ページ指定（種類 -> ページ範囲）。
        output_dir: 個別PDFの書き出し先（`output/records/`）。
        logger: 経過を記録するロガー。
        ocr_cache_dir: OCR結果のキャッシュ先。
        ocr_dpi: OCR時の解像度。
        font: ヘッダ用フォントの登録名。空文字ならヘッダなしです。
        band / size / margin: ヘッダ帯の高さ・文字サイズ・端からの距離（pt）。
        location_cache_dir: ページ判定結果のキャッシュ先。
        jobs: OCRを並行するページ数。

    Returns:
        `(出力パス, ページ情報, 判定方法, 要確認理由, writer)` の5点セット。

    Raises:
        FetchError: いずれかのセクションで対象ページが0件だった場合。
    """
    writer = PdfWriter()
    page_info: list[str] = []
    detections: list[str] = []
    reviews: list[str] = []
    # 出力する順番は学習の順番どおり「問題 → 解答例 → 採点講評」です。
    # 左が内部コード、右がPDFのしおり（アウトライン）に付く名前です。
    sections = (
        ("qs", "過去問題"),
        ("ans", "解答例"),
        ("cmnt", "採点講評"),
    )
    for kind, title in sections:
        location = locate_question(
            pdf_paths[kind],
            qnum,
            overrides.get(kind),
            logger,
            ocr_cache_dir,
            ocr_dpi,
            trim_trailing=(kind == "qs"),
            answer_key=(kind == "ans"),
            location_cache_dir=location_cache_dir,
            jobs=jobs,
        )
        if not location.pages:
            raise FetchError(f"{title}: 出力対象ページが0件")
        # PDFのしおり（目次）に「過去問題」「解答例」…を付けます。
        # あとでPDFリーダーの目次からジャンプできるようになります。
        writer.add_outline_item(title=title, page_number=len(writer.pages))
        reader = PdfReader(str(pdf_paths[kind]))
        for idx in location.pages:
            writer.add_page(reader.pages[idx])
        page_info.append(f"{title}={location.detail} ({location.method}/{location.confidence})")
        detections.append(f"{title}={location.method}({location.confidence})")
        if location.review:
            reviews.append(f"{title}: {location.review}")
        logger.info(
            "行%d %s: ページ %s / 判定 %s / 信頼度 %s%s",
            row,
            title,
            location.detail,
            location.method,
            location.confidence,
            f" / {location.review}" if location.review else "",
        )

    spec = HeaderSpec(
        row=row,
        kubun=record["試験区分"],
        period=record["出題年度期"],
        question=record["問"],
        title=record["タイトル"],
    )
    apply_print_layout(
        writer,
        [(0, len(writer.pages) - 1, spec)],
        logger,
        font,
        band=band,
        size=size,
        margin=margin,
    )
    dest = output_dir / safe_filename(row, record, bu, qnum)
    with dest.open("wb") as fh:
        writer.write(fh)
    return dest, "; ".join(page_info), "; ".join(detections), "; ".join(reviews), writer


def _parse_question(question: str) -> tuple[str, int]:
    """CSV の `問` 列を解釈して `(区分部分, 問番号)` の形で返す。

    例:
        `'午後Ⅰ 問3'` -> `('午後Ⅰ', 3)`
        `'午後 問1'` -> `('午後', 1)`
        `'問1'` -> `('', 1)`（区分なし）

    半角の `午後I` のような表記は、本来の `午後Ⅰ` にそろえます。
    全角数字も半角にそろえてから読みます（表記ゆれの吸収）。

    Raises:
        SkipRecord: 「問N」という形が見つからない場合。
    """
    s = unicodedata.normalize("NFKC", question or "").strip()
    m = re.search(r"問\s*(\d+)", s)
    if not m:
        raise SkipRecord(f"問番号を解釈できません: {question!r}")
    bu = s[: m.start()].strip()
    bu = {"午後I": "午後Ⅰ", "午後II": "午後Ⅱ"}.get(bu, bu)
    return bu, int(m.group(1))


def _configure_logging(output_dir: Path) -> logging.Logger:
    """標準出力（画面）と `run.log` の両方へログを出すロガーを設定する。

    `run.log` は実行のたびに上書きされます（`mode="w"`）。
    画面に出る内容とほぼ同じものがファイルにも残るため、
    あとから実行の経過を確認できます。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("bundler")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = logging.FileHandler(output_dir / "run.log", mode="w", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(sh)
    logger.addHandler(fh)
    return logger


def load_rows(path: Path) -> list[dict[str, str]]:
    """入力CSVを読み込み、行ごとの辞書のリストで返す。

    エンコーディングはBOM付きUTF-8（`utf-8-sig`）です。
    これにより、Excelが付けたBOMがあっても無くても読めます。
    ファイルが無い場合は、OSのエラーがそのまま出ます
    （「`input.csv` が見つからない」場合は、まずファイル名を確認してください）。
    """
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_selection(path: Path | None) -> set[int]:
    """`selection.json` から対象行番号（1始まり）の集合を読み込む。

    `path` が `None` のときは空の集合を返します。
    `"rows"` キーが無いファイルでは、対象0件として扱います。
    """
    if path is None:
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    return {int(x) for x in data.get("rows", [])}


def load_page_overrides(path: Path | None) -> dict[str, dict[str, str]]:
    """`page_overrides.json` を `{'行番号': {'qs': '3-12'}}` の形にそろえる。

    書き方の決まり:

    - 短縮形 `{'31': '3-12'}` は問題冊子（`qs`）への指定として扱います。
    - `_` で始まるキーはコメント用のメモなので無視します
      （例: `"_comment"`、`"_fingerprints"` はここでは読みません）。
    - ファイルが無い場合や `path` が `None` の場合は `{}`（指定なし）を返します。
      `page_overrides.json` は任意ファイルのためです。
    """
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    result: dict[str, dict[str, str]] = {}
    for row, value in data.items():
        if str(row).startswith("_"):
            continue  # コメント用キー
        if isinstance(value, dict):
            result[str(row)] = {str(k): str(v) for k, v in value.items()}
        else:
            result[str(row)] = {"qs": str(value)}
    return result


def _record_fingerprint(record: dict[str, str]) -> str:
    """行番号のずれを検出するための「指紋」（行の目印）を作る。

    形式は `試験区分|出題年度期|問` です（例: `SC|令和6年春|午後 問1`）。
    前後の空白は取り除きます。指紋の詳しい説明は GLOSSARY.md を参照してください。
    """
    return "|".join(
        (record.get(k) or "").strip() for k in ("試験区分", "出題年度期", "問")
    )


def _load_fingerprints(path: Path | None, key: str) -> dict[int, str]:
    """指紋の対応表を `{行番号: 指紋}` の形で読み込む（任意指定）。

    形は変わりやすいので、壊れた項目は黙って飛ばします。
    指紋はあくまで「ずれに気づくための目印」であって、処理対象を決めるものではありません。
    """
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data.get(key, {}) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return {}
    result: dict[int, str] = {}
    for row, value in raw.items():
        try:
            result[int(row)] = str(value)
        except (TypeError, ValueError):
            continue
    return result


def load_selection_fingerprints(path: Path | None) -> dict[int, str]:
    """`selection.json` の `"fingerprints"`（行番号 -> 指紋）を読み込む。"""
    return _load_fingerprints(path, "fingerprints")


def load_page_overrides_fingerprints(path: Path | None) -> dict[int, str]:
    """`page_overrides.json` の `"_fingerprints"`（行番号 -> 指紋）を読み込む。"""
    return _load_fingerprints(path, "_fingerprints")


def _check_fingerprints(
    rows: list[dict[str, str]],
    fingerprints: dict[int, str],
    label: str,
    logger: logging.Logger,
) -> None:
    """行番号と指紋の対応を確認し、不一致を警告する。

    警告だけを出し、`selected`（対象行）自体は変更しません。
    指紋は「CSVの行がずれていないか教えてくれる目印」であって、
    処理対象を決めるものではないためです。
    """
    for row_no in sorted(fingerprints):
        expected = fingerprints[row_no]
        if not 1 <= row_no <= len(rows):
            logger.warning(
                "%s の指紋: 行%d はCSVの範囲外です（%s）",
                label, row_no, expected,
            )
            continue
        actual = _record_fingerprint(rows[row_no - 1])
        if actual != expected:
            logger.warning(
                "%s の指紋不一致（行%d）: 指定=%s / 現在=%s。"
                "CSVの行がずれている可能性があります",
                label, row_no, expected, actual,
            )


def _warn_if_no_target(
    selected: set[int], use_all: bool, logger: logging.Logger
) -> None:
    """対象行が0件のとき、次の一手（rows への記入か `--all`）を警告する。

    `selection.json` の既定（`rows` が空）のまま実行すると、何も処理せず
    正常終了してしまうため、「動かない」ように見えるのを防ぎます。
    """
    if use_all or selected:
        return
    logger.warning(
        "対象行が0件です。selection.json の rows に処理したい行番号を書くか、"
        "--all を指定してください（rows が空のままでは何も処理されません）"
    )


def _positive_int(value: str) -> int:
    """「1以上の整数」だけを受け付ける、コマンドライン用の変換関数。

    `--jobs 0` のように無意味な値を渡されたときに、
    分かりやすいメッセージで止めます。
    """
    ivalue = int(value)
    if ivalue < 1:
        raise argparse.ArgumentTypeError("1以上を指定してください")
    return ivalue


def _build_parser() -> argparse.ArgumentParser:
    """コマンドライン引数の定義を作る（`--help` の表示のもと）。

    既定値やオプション名は、docs/DETAILS.md の「コマンドライン引数」の表や
    テスト（`tests/test_cli.py` の `ParserTests`）と揃っている必要があります。
    変えるときは、そちらも一緒に直してください。

    `help` に書いた文字列は `python3 bundler.py --help` でそのまま表示されます。
    初めての方が迷わないよう、各オプションが何のためにあるかを平たい言葉で説明しています。
    """
    # description はモジュールの docstring 冒頭の段落をそのまま使う（二重管理を避ける）。
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", 1)[0].strip()
    )
    parser.add_argument(
        "--input", type=Path, default=Path("input.csv"),
        help="入力CSV（処理したい過去問の一覧）。既定: input.csv",
    )
    parser.add_argument(
        "--selection", type=Path, default=Path("selection.json"),
        help="対象行を指定するJSON。既定: selection.json",
    )
    parser.add_argument(
        "--page-overrides", type=Path, default=Path("page_overrides.json"),
        help="ページ範囲を手動で直すJSON（任意）。既定: page_overrides.json",
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=Path("cache"),
        help="HTML/PDFキャッシュの保存先。既定: cache",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=Path("output"),
        help="出力先フォルダ。既定: output（前回生成のPDFは実行時に削除されます）",
    )
    parser.add_argument(
        "--ocr-cache-dir", type=Path, default=Path("cache/ocr"),
        help="OCR結果のキャッシュ先。既定: cache/ocr",
    )
    parser.add_argument(
        "--location-cache-dir", type=Path, default=Path("cache/locations"),
        help="ページ範囲判定結果のキャッシュ先。既定: cache/locations",
    )
    parser.add_argument(
        "--ocr-dpi", type=int, default=110,
        help="OCR時にPDFを画像化するときの解像度（DPI）。既定: 110",
    )
    parser.add_argument(
        "--jobs", type=_positive_int, default=None,
        help="OCRのページ並列数（既定: 自動・最大4。1で順番に処理）",
    )
    parser.add_argument(
        "--no-header", action="store_true",
        help="ヘッダを付けない（A4化は維持されます）",
    )
    parser.add_argument(
        "--header-font", type=Path, default=None,
        help="ヘッダ描画用の日本語TTFファイルのパス（既定: 自動で探す）",
    )
    parser.add_argument(
        "--header-band", type=float, default=14.0,
        help="ヘッダ帯の高さ（pt）。既定: 14",
    )
    parser.add_argument(
        "--header-size", type=float, default=8.0,
        help="ヘッダ文字のサイズ（pt）。既定: 8",
    )
    parser.add_argument(
        "--print-margin", type=float, default=22.68,
        help="用紙端からヘッダ帯までの距離（pt、既定8mm）",
    )
    parser.add_argument(
        "--delay", type=float, default=1.5,
        help="リクエスト間隔（秒）。既定: 1.5",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="HTML/PDFキャッシュを使わず再取得する（OCR・判定キャッシュには効きません）",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="selection.json を無視して全行を対象にする（サンプル確認などに便利です）",
    )
    return parser


def _cleanup_old_outputs(output_dir: Path, logger: logging.Logger) -> None:
    """前回実行で作られた成果物を片付ける（対象行変更時の残骸も消す）。

    消すのは「このツールが生成するPDF」だけです。対象行が前回と異なると、
    再生成されない章の古いPDFが残り、別々の実行結果が混ざってしまいます。
    そのため `bundled.pdf` と章別PDFも、実行の最初に消します。

    詳しい「消えるもの・残るもの」は README.md を参照してください。
    """
    records_dir = output_dir / "records"
    records_dir.mkdir(parents=True, exist_ok=True)
    for stale in sorted(records_dir.glob("*.pdf")):
        stale.unlink()
        logger.info("旧個別PDFを削除: records/%s", stale.name)
    for old in sorted(output_dir.glob("[0-9][0-9][0-9]_*.pdf")):
        old.unlink()
        logger.info("旧個別PDFを削除: %s", old.name)
    stale_bundles = [output_dir / "bundled.pdf", *sorted(output_dir.glob("第*.pdf"))]
    for old in stale_bundles:
        if old.is_file():
            old.unlink()
            logger.info("旧結合PDFを削除: %s", old.name)


def _resolve_jobs(value: int | None) -> int:
    """OCRの並列数（同時に読み進めるページ数）を決める。

    未指定なら必ずCPUの数以下・最大4までにします。
    並行しすぎるとパソコンが重くなるためです。
    """
    if value is None:
        return min(4, os.cpu_count() or 1)
    return value


def _resolve_font(args, logger: logging.Logger) -> str:
    """ヘッダ用フォントを決める。

    `--no-header` が指定されたときは空文字を返します
    （呼び出し側は空文字を見て「ヘッダなし」と判断します）。
    フォントが見つからなかった場合も空文字を返し、警告を出して続行します。
    """
    if args.no_header:
        logger.info("--no-header: ヘッダなしで A4 正規化のみ行います")
        return ""
    font = find_font(args.header_font, logger)
    if not font:
        logger.warning("ヘッダを挿入できませんでした (フォント未検出)。A4 正規化のみ行います")
    return font


def main(argv: list[str] | None = None) -> int:
    """プログラム全体を実行する（司令塔）。

    手順:

    1. オプションを解釈し、ログの出力先を用意する
    2. CSVとJSON設定を読み込み、指紋のずれを警告する
    3. 前回生成されたPDFを片付ける
    4. 対象行を1行ずつ処理する（1行失敗しても残りは続ける）
    5. 全体PDFと章別PDFを書き出す
    6. `report.csv` と件数のログを出す

    Args:
        argv: コマンドライン引数の一覧。テストから呼ぶとき等に渡します。
              `None` のときは実際のコマンドライン引数を使います。

    Returns:
        終了コード。エラーが1件も無ければ `0`、1件でもあれば `1` です。
        スキップだけのときは `0` です（意図的なスキップは正常扱いです）。
    """
    args = _build_parser().parse_args(argv)

    # --- 手順1〜2: ログを用意し、設定を読み込む ---
    logger = _configure_logging(args.output_dir)
    rows = load_rows(args.input)
    selected = load_selection(args.selection)
    overrides = load_page_overrides(args.page_overrides)
    if overrides:
        logger.info("ページ範囲オーバーライド: %s", overrides)
    if args.all:
        selected = set(range(1, len(rows) + 1))
        logger.warning("--all 指定: 全 %d 行を対象にします", len(rows))
    _warn_if_no_target(selected, args.all, logger)
    if not args.all:
        _check_fingerprints(
            rows,
            load_selection_fingerprints(args.selection),
            "selection.json",
            logger,
        )
    _check_fingerprints(
        rows,
        load_page_overrides_fingerprints(args.page_overrides),
        "page_overrides.json",
        logger,
    )

    # --- 手順3: 取得部品・フォント・並列数を準備し、古い成果物を片付ける ---
    fetcher = Fetcher(args.cache_dir, args.delay, args.force, logger)
    font = _resolve_font(args, logger)
    jobs = _resolve_jobs(args.jobs)
    logger.info("OCR並列数: %d", jobs)
    _cleanup_old_outputs(args.output_dir, logger)

    # --- 手順4: 対象行を1行ずつ処理する ---
    # `results` は report.csv の行になります。
    # `bundle` が全体PDF、`chapter_writers` が章別PDFのもとです。
    results: list[Result] = []
    bundle = PdfWriter()
    chapter_writers: dict[str, PdfWriter] = {}
    chapter_titles: dict[str, str] = {}

    for row_no, record in enumerate(rows, start=1):
        if row_no not in selected:
            continue
        base = Result(
            row=row_no,
            kubun=record["試験区分"],
            period=record["出題年度期"],
            question=record["問"],
            title=record["タイトル"],
            status="error",
        )
        logger.info("--- 行 %d: %s %s %s ---", row_no, base.kubun, base.period, base.question)
        try:
            # 年度表記をURLの一部と期に直し、対象外でないか確認する
            slug, season = parse_period(base.period)
            check_cbt_move(base.kubun, base.period)
            # 「午後Ⅰ 問3」のような表記から、区分と問番号を取り出す
            bu, qnum = _parse_question(base.question)
            # 年度ページから3種類のPDFリンクを探す
            urls = find_pdf_urls(fetcher, slug, season, base.kubun, bu)
            missing = [k for k in ("qs", "ans", "cmnt") if k not in urls]
            if missing:
                raise FetchError(f"PDFリンク不足: {', '.join(missing)}")

            pdf_paths = {
                kind: fetcher.get(url, "pdf", ".pdf") for kind, url in urls.items()
            }
            dest, pages, detection, review, record_writer = build_record_pdf(
                row_no,
                record,
                bu,
                qnum,
                pdf_paths,
                overrides.get(str(row_no), {}),
                args.output_dir / "records",
                logger,
                args.ocr_cache_dir,
                args.ocr_dpi,
                font,
                args.header_band,
                args.header_size,
                args.print_margin,
                args.location_cache_dir,
                jobs=jobs,
            )

            # 既にレイアウト済みの writer を直接マージ（再読み込み・二重適用なし）
            bundle.append(record_writer)
            chapter = record["章"]
            if chapter not in chapter_writers:
                chapter_writers[chapter] = PdfWriter()
                chapter_titles[chapter] = record["章タイトル"]
            chapter_writers[chapter].append(record_writer)

            base.status = "ok"
            base.output = f"records/{dest.name}"
            base.pages = pages
            base.detection = detection
            base.review = review
            logger.info("出力: %s (%s)", dest.name, pages)
        except SkipRecord as exc:
            # 対象外として意図的にスキップした行です（エラーではありません）。
            base.status = "skip"
            base.reason = str(exc)
            logger.info("スキップ: %s", exc)
        except Exception as exc:  # noqa: BLE001 - 一覧に残して継続
            # 1行の失敗で全体を止めないため、ここで捕まえて記録し、次へ進みます。
            base.reason = f"{type(exc).__name__}: {exc}"
            logger.error("失敗: %s", base.reason)
        results.append(base)

    # --- 手順5: 全体PDFと章別PDFを書き出す ---
    created = int(
        finalize_bundle(bundle, args, logger, font, args.output_dir / "bundled.pdf")
    )
    chapter_count = 0
    for chapter, writer in chapter_writers.items():
        path = args.output_dir / chapter_filename(chapter, chapter_titles[chapter])
        chapter_count += int(finalize_bundle(writer, args, logger, font, path))
    logger.info("章別PDF: %d件 (%s)", chapter_count, ", ".join(chapter_writers) or "なし")

    # --- 手順6: レポートを書き、集計をログに出す ---
    report = args.output_dir / "report.csv"
    write_report(report, results)
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    logger.info(
        "完了: 対象%d件 (ok=%d, skip=%d, error=%d), 全体PDF=%d, 章別PDF=%d",
        len(results),
        counts.get("ok", 0),
        counts.get("skip", 0),
        counts.get("error", 0),
        created,
        chapter_count,
    )
    review_rows = [r for r in results if r.review]
    logger.info(
        "ページ範囲判定: %s",
        "; ".join(f"行{r.row}={r.detection}" for r in results if r.detection) or "なし",
    )
    logger.info(
        "要確認: %d件%s",
        len(review_rows),
        (": " + ", ".join(f"行{r.row}" for r in review_rows)) if review_rows else "",
    )
    logger.info("一覧: %s", report)
    return 0 if counts.get("error", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
