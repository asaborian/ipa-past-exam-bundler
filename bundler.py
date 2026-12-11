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
import time
import unicodedata
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader, PdfWriter

from page_locator import locate_question
from header import HeaderSpec, apply_print_layout, find_font

IPA_BASE = "https://www.ipa.go.jp/shiken/mondai-kaiotu/"
PAGE_URL = "{base}{slug}.html"

# 年度表記 -> (年度ページ slug, 期). 平成20年度以前は対象外。
_SEASON_MARK = {"haru": "春期", "aki": "秋期", "oct": "10月", "special": "特別試験"}

# 試験区分が CBT に移行し、このページでは扱えない組み合わせ
CBT_MOVED_KUBUN = {"FE", "SG"}
CBT_MOVED_FROM = (5, 0)  # 令和5年度以降


class SkipRecord(Exception):
    """対象外レコード（ログ・一覧には残すが取得しない）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FetchError(Exception):
    """取得失敗。"""


@dataclass
class Result:
    row: int
    kubun: str
    period: str
    question: str
    title: str
    status: str
    reason: str = ""
    output: str = ""
    pages: str = ""
    detection: str = ""
    review: str = ""


@dataclass
class Fetcher:
    """ローカルキャッシュ付きの控えめな HTTP 取得クライアント。"""

    cache_dir: Path
    delay: float
    force: bool
    logger: logging.Logger
    timeout: int = 60
    retries: int = 3
    _last_request: float = field(default=0.0, repr=False)

    def __post_init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "ipa-past-exam-bundler/0.1 (personal study prototype)",
                "Accept-Language": "ja,en;q=0.8",
            }
        )

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request = time.monotonic()

    def get(self, url: str, subdir: str, ext: str) -> Path:
        key = sha256(url.encode("utf-8")).hexdigest()[:16]
        dest = self.cache_dir / subdir / f"{key}{ext}"
        if dest.exists() and not self.force:
            self.logger.info("キャッシュ利用: %s", dest.name)
            return dest

        self.cache_dir.joinpath(subdir).mkdir(parents=True, exist_ok=True)
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._throttle()
            try:
                self.logger.info("GET %s (試行 %d/%d)", url, attempt, self.retries)
                resp = self.session.get(url, timeout=self.timeout)
                if resp.status_code == 404:
                    raise FetchError("404 Not Found") from None
                tmp = dest.with_suffix(dest.suffix + ".tmp")
                tmp.write_bytes(resp.content)
                os.replace(tmp, dest)
                return dest
            except Exception as exc:  # noqa: BLE001 - 再試行して最終的に例外へ
                last_error = exc
                self.logger.warning("取得失敗 (%s): %s", url, exc)
                if isinstance(exc, FetchError) and "404" in str(exc):
                    break  # 存在しないURLは再試行しない
                if attempt < self.retries:
                    time.sleep(min(2 ** attempt, 8))

        raise FetchError(f"{url} の取得に失敗: {last_error}")


def parse_period(value: str) -> tuple[str, str]:
    """'令和6年春' -> ('2024r06', 'haru') のように変換する。"""
    s = (value or "").strip()
    if m := re.fullmatch(r"平成(\d+)年(春|秋)", s):
        heisei, season = int(m.group(1)), m.group(2)
        if heisei <= 20:
            raise SkipRecord("平成20年度以前はIPA公式サイト掲載対象外")
        # 平成23年度春期は東日本大震災で中止となり、IPAは「特別試験」として実施した。
        # CSV の「平成23年春」はこの特別試験を指す。
        if heisei == 23 and season == "春":
            return "2011h23", "special"
        return f"{1988 + heisei:04d}h{heisei:02d}", "haru" if season == "春" else "aki"
    if m := re.fullmatch(r"令和元年(春|秋)", s):
        return "2019h31", "haru" if m.group(1) == "春" else "aki"
    if m := re.fullmatch(r"令和(\d+)年(春|秋)", s):
        reiwa, season = int(m.group(1)), m.group(2)
        return f"{2018 + reiwa:04d}r{reiwa:02d}", "haru" if season == "春" else "aki"
    if m := re.fullmatch(r"令和(\d+)年10月", s):
        return f"{2018 + int(m.group(1)):04d}r{int(m.group(1)):02d}", "oct"
    raise SkipRecord(f"年度表記を解釈できません: {s!r}")


def check_cbt_move(kubun: str, period: str) -> None:
    """令和5年度以降の FE/SG は別サイト公開のため対象外。"""
    if kubun not in CBT_MOVED_KUBUN:
        return
    if "令和" not in period:
        return
    if period.startswith("令和元年"):
        return
    m = re.match(r"令和(\d+)年", period)
    if m and (int(m.group(1)), 0) >= CBT_MOVED_FROM:
        raise SkipRecord("令和5年度以降のFE/SGはCBT移行のため別サイト掲載")


def parse_question(question: str) -> tuple[str, int]:
    """'午後Ⅰ 問3' -> ('午後Ⅰ', 3)"""
    s = unicodedata.normalize("NFKC", question or "").strip()
    m = re.search(r"問\s*(\d+)", s)
    if not m:
        raise SkipRecord(f"問番号を解釈できません: {question!r}")
    bu = s[: m.start()].strip()
    bu = {"午後I": "午後Ⅰ", "午後II": "午後Ⅱ"}.get(bu, bu)
    return bu, int(m.group(1))


def _label_to_kind(label: str) -> str | None:
    if "問題冊子" in label:
        return "qs"
    if "解答例" in label:
        return "ans"
    if "採点講評" in label:
        return "cmnt"
    return None


_LINK_CACHE: dict[tuple[str, str, str, str], dict[str, str]] = {}


def find_pdf_urls(
    fetcher: Fetcher, slug: str, season: str, kubun: str, bu: str
) -> dict[str, str]:
    """年度ページを解析し、対象・期・試験区分の PDF URL を kind 別に返す。

    年度ページのBeautifulSoup解析は同じ組み合わせで何度も発生するため、
    実行中は結果をキャッシュする。
    """
    key = (slug, season, kubun, bu)
    if key in _LINK_CACHE:
        return _LINK_CACHE[key]
    html_path = fetcher.get(
        PAGE_URL.format(base=IPA_BASE, slug=slug), "html", ".html"
    )
    soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
    marker = _SEASON_MARK[season]

    for h3 in soup.find_all("h3"):
        if marker not in h3.get_text(" ", strip=True):
            continue

        # この期のセクション内だけを走査する
        node = h3.find_next_sibling()
        while node is not None and node.name != "h3":
            if node.name == "h4" and f"（{kubun}）" in node.get_text(" ", strip=True):
                links: dict[str, str] = {}
                inner = node.find_next_sibling()
                while inner is not None and inner.name not in ("h3", "h4"):
                    # dt/dd は <dl> や <div> の中に入れ子になっているため、
                    # 直下の兄弟に限らず配下の dt も走査する。
                    dts = [inner] if inner.name == "dt" else inner.find_all("dt")
                    for dt in dts:
                        if dt.get_text(" ", strip=True) != bu:
                            continue
                        dd = dt.find_next_sibling("dd")
                        if dd is None:
                            continue
                        for a in dd.find_all("a", href=True):
                            kind = _label_to_kind(a.get_text(" ", strip=True))
                            if kind:
                                links[kind] = urljoin(IPA_BASE, a["href"])
                    inner = inner.find_next_sibling()
                if links:
                    _LINK_CACHE[key] = links
                    return links
            node = node.find_next_sibling()

    raise SkipRecord(
        f"該当PDFが見つからない (slug={slug}, 期={marker}, 区分={kubun}, 午後={bu})"
    )


def safe_filename(row: int, record: dict[str, str], bu: str, qnum: int) -> str:
    period = re.sub(r"[^\w一-龥]", "", record["出題年度期"])
    bu_s = bu.replace("Ⅰ", "I").replace("Ⅱ", "II").replace(" ", "")
    return f"{row:03d}_{record['試験区分']}_{period}_{bu_s}_問{qnum}.pdf"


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


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_selection(path: Path | None) -> set[int]:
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


def configure_logging(output_dir: Path) -> logging.Logger:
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


def chapter_filename(chapter: str, title: str) -> str:
    """章・章タイトルから章別PDFのファイル名を作る。"""
    name = f"{chapter}_{title}".strip()
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    return f"{name}.pdf"


def finalize_bundle(
    writer: PdfWriter,
    args,
    logger: logging.Logger,
    font: str,
    path: Path,
) -> bool:
    """既にレイアウト済みのページを結合PDFとして書き出す。"""
    if not writer.pages:
        return False
    with path.open("wb") as fh:
        writer.write(fh)
    logger.info(
        "結合PDF: %s (%dページ%s)",
        path.relative_to(args.output_dir),
        len(writer.pages),
        "" if font else ", ヘッダなし",
    )
    return True


def write_report(path: Path, results: Iterable[Result]) -> None:
    fields = [
        "row", "status", "reason", "kubun", "period", "question", "title",
        "output", "pages", "detection", "review",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for r in results:
            writer.writerow(
                {
                    "row": r.row,
                    "status": r.status,
                    "reason": r.reason,
                    "kubun": r.kubun,
                    "period": r.period,
                    "question": r.question,
                    "title": r.title,
                    "output": r.output,
                    "pages": r.pages,
                    "detection": r.detection,
                    "review": r.review,
                }
            )


def main(argv: list[str] | None = None) -> int:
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
    args = parser.parse_args(argv)

    logger = configure_logging(args.output_dir)
    rows = load_rows(args.input)
    selected = load_selection(args.selection)
    overrides = load_page_overrides(args.page_overrides)
    if overrides:
        logger.info("ページ範囲オーバーライド: %s", overrides)
    if args.all:
        selected = set(range(1, len(rows) + 1))
        logger.warning("--all 指定: 全 %d 行を対象にします", len(rows))

    fetcher = Fetcher(args.cache_dir, args.delay, args.force, logger)
    results: list[Result] = []
    bundle = PdfWriter()

    font = "" if args.no_header else find_font(args.header_font, logger)
    if args.no_header:
        logger.info("--no-header: ヘッダなしで A4 正規化のみ行います")
    elif not font:
        logger.warning("ヘッダを挿入できませんでした (フォント未検出)。A4 正規化のみ行います")

    records_dir = args.output_dir / "records"
    records_dir.mkdir(parents=True, exist_ok=True)
    # CSV変更で古いファイル名の成果物が残らないよう、個別PDFは毎回作り直す
    for stale in records_dir.glob("*.pdf"):
        stale.unlink()
        logger.info("旧個別PDFを削除: records/%s", stale.name)
    # 旧方式で output 直下に置かれた個別PDFを片付け、records/ に統一する
    for old in args.output_dir.glob("[0-9][0-9][0-9]_*.pdf"):
        old.unlink()
        logger.info("旧個別PDFを削除: %s", old.name)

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
            bu, qnum = parse_question(base.question)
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
                records_dir,
                logger,
                args.ocr_cache_dir,
                args.ocr_dpi,
                font,
                args.header_band,
                args.header_size,
                args.print_margin,
                args.location_cache_dir,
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

    created = 0
    if finalize_bundle(bundle, args, logger, font, args.output_dir / "bundled.pdf"):
        created += 1
    chapter_count = 0
    for chapter, writer in chapter_writers.items():
        path = args.output_dir / chapter_filename(chapter, chapter_titles[chapter])
        if finalize_bundle(writer, args, logger, font, path):
            chapter_count += 1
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
    logger.info("要確認: %d件%s", len(review_rows), (": " + ", ".join(f"行{r.row}" for r in review_rows)) if review_rows else "")
    logger.info("一覧: %s", report)
    return 0 if counts.get("error", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
