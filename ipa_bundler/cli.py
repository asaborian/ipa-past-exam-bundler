#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IPA 公式の過去問ページから過去問題・解答例・採点講評を取得し、
学習用の順番（過去問題 -> 解答例 -> 採点講評）に再構成して PDF で出力するプロトタイプ。

使い方:
    python3 -m pip install -r requirements.txt
    python3 bundler.py --input input.csv --selection selection.json

詳細は README.md を参照。
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
import unicodedata
from pathlib import Path

from pypdf import PdfReader, PdfWriter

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
    """1レコード分の PDF を 過去問題 -> 解答例 -> 採点講評 の順で結合する。

    レイアウト適用・書き出しをここで1回だけ行い、結合用に writer も返す。
    戻り値: (出力パス, ページ情報, 判定方法, 要確認理由, writer)
    """
    writer = PdfWriter()
    page_info: list[str] = []
    detections: list[str] = []
    reviews: list[str] = []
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
    """CSVの '問' 列を解釈して ('午後Ⅰ', 3) のように返す。"""
    s = unicodedata.normalize("NFKC", question or "").strip()
    m = re.search(r"問\s*(\d+)", s)
    if not m:
        raise SkipRecord(f"問番号を解釈できません: {question!r}")
    bu = s[: m.start()].strip()
    bu = {"午後I": "午後Ⅰ", "午後II": "午後Ⅱ"}.get(bu, bu)
    return bu, int(m.group(1))


def _configure_logging(output_dir: Path) -> logging.Logger:
    """標準出力と run.log の両方へログを出すロガーを設定する。"""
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
    """入力CSVを読み込む（BOM付きUTF-8）。"""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_selection(path: Path | None) -> set[int]:
    """selection.json から対象行番号（1始まり）を読み込む。"""
    if path is None:
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    return {int(x) for x in data.get("rows", [])}


def load_page_overrides(path: Path | None) -> dict[str, dict[str, str]]:
    """page_overrides.json を {'行番号': {'qs': '3-12'}} の形に正規化する。

    短縮形 {'行番号': '3-12'} は問題冊子(qs)への指定として扱う。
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
    """行番号のずれを検出するためのレコード指紋（試験区分|出題年度期|問）。"""
    return "|".join(
        (record.get(k) or "").strip() for k in ("試験区分", "出題年度期", "問")
    )


def _load_fingerprints(path: Path | None, key: str) -> dict[int, str]:
    """{'31': 'SC|...'} 形式の指紋を {行番号: 指紋} で読み込む（任意指定）。"""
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
    """selection.json の "fingerprints"（行番号→指紋）を読み込む。"""
    return _load_fingerprints(path, "fingerprints")


def load_page_overrides_fingerprints(path: Path | None) -> dict[int, str]:
    """page_overrides.json の "_fingerprints"（行番号→指紋）を読み込む。"""
    return _load_fingerprints(path, "_fingerprints")


def _check_fingerprints(
    rows: list[dict[str, str]],
    fingerprints: dict[int, str],
    label: str,
    logger: logging.Logger,
) -> None:
    """行番号と指紋の対応を確認し、不一致を警告する（対象行自体は変えない）。"""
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


def _positive_int(value: str) -> int:
    ivalue = int(value)
    if ivalue < 1:
        raise argparse.ArgumentTypeError("1以上を指定してください")
    return ivalue


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("input.csv"))
    parser.add_argument("--selection", type=Path, default=Path("selection.json"))
    parser.add_argument(
        "--page-overrides", type=Path, default=Path("page_overrides.json")
    )
    parser.add_argument("--cache-dir", type=Path, default=Path("cache"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument(
        "--ocr-cache-dir", type=Path, default=Path("cache/ocr")
    )
    parser.add_argument(
        "--location-cache-dir", type=Path, default=Path("cache/locations"),
        help="ページ範囲判定結果のキャッシュ",
    )
    parser.add_argument("--ocr-dpi", type=int, default=110)
    parser.add_argument(
        "--jobs", type=_positive_int, default=None,
        help="OCRのページ並列数(既定: 自動・最大4)",
    )
    parser.add_argument(
        "--no-header", action="store_true", help="結合PDFへの確認用ヘッダ挿入を無効化"
    )
    parser.add_argument(
        "--header-font", type=Path, default=None, help="ヘッダ用日本語TTFのパス"
    )
    parser.add_argument("--header-band", type=float, default=14.0, help="上部帯の高さ(pt)")
    parser.add_argument("--header-size", type=float, default=8.0, help="ヘッダ文字サイズ(pt)")
    parser.add_argument(
        "--print-margin", type=float, default=22.68,
        help="用紙端からヘッダ帯までの距離(pt、既定8mm)",
    )
    parser.add_argument("--delay", type=float, default=1.5, help="リクエスト間隔(秒)")
    parser.add_argument("--force", action="store_true", help="キャッシュを無視して再取得")
    parser.add_argument(
        "--all", action="store_true", help="selection.json を無視し全行を対象にする(実験用)"
    )
    return parser


def _cleanup_old_outputs(output_dir: Path, logger: logging.Logger) -> None:
    """前回実行の成果物を片付ける（対象行の変更時の残骸も消す）。

    bundled.pdf と章別PDFも前回実行の成果物として消す。対象行が前回の実行と
    異なると、再生成されない章の古いPDFが残り、別々の実行結果が混ざってしまう。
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
    """OCR並列数を決める（未指定ならCPU数・最大4）。"""
    if value is None:
        return min(4, os.cpu_count() or 1)
    return value


def _resolve_font(args, logger: logging.Logger) -> str:
    """ヘッダ用フォントを解決する（--no-header なら空文字）。"""
    if args.no_header:
        logger.info("--no-header: ヘッダなしで A4 正規化のみ行います")
        return ""
    font = find_font(args.header_font, logger)
    if not font:
        logger.warning("ヘッダを挿入できませんでした (フォント未検出)。A4 正規化のみ行います")
    return font


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    logger = _configure_logging(args.output_dir)
    rows = load_rows(args.input)
    selected = load_selection(args.selection)
    overrides = load_page_overrides(args.page_overrides)
    if overrides:
        logger.info("ページ範囲オーバーライド: %s", overrides)
    if args.all:
        selected = set(range(1, len(rows) + 1))
        logger.warning("--all 指定: 全 %d 行を対象にします", len(rows))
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

    fetcher = Fetcher(args.cache_dir, args.delay, args.force, logger)
    font = _resolve_font(args, logger)
    jobs = _resolve_jobs(args.jobs)
    logger.info("OCR並列数: %d", jobs)
    _cleanup_old_outputs(args.output_dir, logger)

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
            slug, season = parse_period(base.period)
            check_cbt_move(base.kubun, base.period)
            bu, qnum = _parse_question(base.question)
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
            base.status = "skip"
            base.reason = str(exc)
            logger.info("スキップ: %s", exc)
        except Exception as exc:  # noqa: BLE001 - 一覧に残して継続
            base.reason = f"{type(exc).__name__}: {exc}"
            logger.error("失敗: %s", base.reason)
        results.append(base)

    created = int(
        finalize_bundle(bundle, args, logger, font, args.output_dir / "bundled.pdf")
    )
    chapter_count = 0
    for chapter, writer in chapter_writers.items():
        path = args.output_dir / chapter_filename(chapter, chapter_titles[chapter])
        chapter_count += int(finalize_bundle(writer, args, logger, font, path))
    logger.info("章別PDF: %d件 (%s)", chapter_count, ", ".join(chapter_writers) or "なし")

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
