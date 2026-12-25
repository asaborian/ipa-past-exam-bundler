#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export per-question study text files from cache/ocr and output/records PDFs.

Zero network access: uses only local cache/html, cache/pdf, cache/ocr,
output/report.csv, and output/records/*.pdf (via pdftotext).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse_page_range(pages_field: str, label: str) -> tuple[int, int] | None:
    """Parse 1-based inclusive page range like '過去問題=6-9' from report.csv."""
    m = re.search(rf"{re.escape(label)}=(\d+)-(\d+)", pages_field)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def pdftotext_pages(pdf_path: Path) -> list[str]:
    """Extract text split by form-feed page breaks using pdftotext."""
    res = subprocess.run(
        ["pdftotext", "-layout", str(pdf_path), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return []
    return res.stdout.split("\x0c")


def build_ocr_lookup(cache_ocr_dir: Path, cache_pdf_dir: Path) -> dict[str, Path]:
    """Map source PDF sha256[:16] -> ocr json path."""
    ocr_by_hash: dict[str, Path] = {}
    for p in cache_ocr_dir.glob("*.json"):
        ocr_by_hash[p.stem] = p
    return ocr_by_hash


def main() -> int:
    parser = argparse.ArgumentParser(
        description="cache/ocr と output/records から問題ごとの学習用テキストを書き出す"
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "output" / "texts",
        help="出力先ディレクトリ (既定: output/texts)",
    )
    parser.add_argument(
        "--chapter",
        type=int,
        default=None,
        help="特定の章だけ出力 (例: 3)",
    )
    args = parser.parse_args()

    # Load chapter map from input.csv
    row_chapter: dict[str, str] = {}
    with (ROOT / "input.csv").open(encoding="utf-8-sig") as f:
        for idx, r in enumerate(csv.DictReader(f), 1):
            row_chapter[str(idx)] = r["章"].strip()

    report_path = ROOT / "output" / "report.csv"
    if not report_path.exists():
        print(f"ERROR: {report_path} が見つかりません", file=sys.stderr)
        return 1

    cache_dir = ROOT / "cache"
    cache_ocr_dir = cache_dir / "ocr"
    cache_pdf_dir = cache_dir / "pdf"
    ocr_by_hash = build_ocr_lookup(cache_ocr_dir, cache_pdf_dir)

    # Pre-index all cache/pdf files that have an OCR cache entry
    # and match by page text fingerprint if URL lookup isn't available.
    print(f"cache/ocr entries: {len(ocr_by_hash)}")

    # Build a fast index of PDFs in cache/pdf that have OCR JSON
    ocr_pdf_hashes: dict[str, dict[str, str]] = {}
    for ocr_path in sorted(cache_ocr_dir.glob("*.json")):
        try:
            ocr_pdf_hashes[ocr_path.stem] = json.loads(
                ocr_path.read_text(encoding="utf-8")
            )
        except Exception:
            continue

    args.out_dir.mkdir(parents=True, exist_ok=True)

    # Map record PDFs -> exact source OCR JSON by matching answer/period/question
    # header text or first-page content from cache/ocr using pdftotext as fallback.
    # For reliability and speed, match using report.csv metadata against cache/html
    # (zero network) and verify page count.
    period_url_cache: dict[str, str] = {}
    for html_path in sorted((cache_dir / "html").glob("*.html")):
        period_url_cache[html_path.name] = html_path.read_text(
            encoding="utf-8", errors="ignore"
        )

    rows = list(csv.DictReader(report_path.open(encoding="utf-8-sig")))
    exported = 0
    ocr_hits = 0
    text_hits = 0
    missing_body = 0

    for row in rows:
        if row.get("status") != "ok":
            continue
        rnum = row["row"].strip()
        ch = row_chapter.get(rnum, "")
        if args.chapter is not None and ch != f"第{args.chapter}章":
            continue

        out_rel = row["output"].strip()
        rec_pdf = ROOT / "output" / out_rel
        if not rec_pdf.exists():
            continue

        stem = rec_pdf.stem
        out_txt = args.out_dir / f"{stem}.txt"

        pages_meta = row.get("pages", "")
        q_range = parse_page_range(pages_meta, "過去問題")
        rec_pages = pdftotext_pages(rec_pdf)

        # Count how many non-header characters the record PDF itself already has
        rec_body_pages = []
        if q_range:
            n_q = q_range[1] - q_range[0] + 1
            rec_body_pages = rec_pages[:n_q]
            rec_tail_pages = rec_pages[n_q:]
        else:
            rec_tail_pages = rec_pages

        body_text = "\n\n".join(p.strip() for p in rec_body_pages if p.strip())
        # Strip the repeated "#NN | kubun | ..." header line before measuring real text
        body_clean = re.sub(r"^#\d+\s*\|.*$", "", body_text, flags=re.M).strip()
        tail_text = "\n\n".join(p.strip() for p in rec_tail_pages if p.strip())

        source_kind = "text"
        if len(body_clean) < 200 and q_range:
            # Try to find matching OCR JSON from cache/ocr by matching period + question text
            start_i, end_i = q_range[0] - 1, q_range[1] - 1
            best_text = ""
            best_score = 0
            kubun = row["kubun"].strip()
            period = row["period"].strip()
            q_label = row["question"].strip().replace(" ", "")
            # Normalize e.g. 午後Ⅰ 問2 -> 問2
            q_num_m = re.search(r"問\s*(\d+)", q_label)
            q_num_pat = re.compile(rf"問\s*{q_num_m.group(1)}\b") if q_num_m else None
            # Year pattern e.g. 平成25年 -> 平成\s*25\s*年
            yr_m = re.search(r"(平成|令和)\s*(\d+|元)\s*年", period)
            yr_pat = (
                re.compile(rf"{yr_m.group(1)}\s*{yr_m.group(2)}\s*年")
                if yr_m
                else None
            )
            season = "春" if "春" in period else ("秋" if "秋" in period else "")
            kubun_kw = {
                "SC": "安全確保支援士|セキュリティスペシャリスト",
                "AP": "応用情報",
                "FE": "基本情報",
                "SV": "セキュリティアドミニストレータ|情報セキュリティ",
            }.get(kubun, kubun)

            for ocr_pages in ocr_pdf_hashes.values():
                if str(start_i) not in ocr_pages or str(end_i) not in ocr_pages:
                    continue
                cover = ocr_pages.get("0", "") + "\n" + ocr_pages.get("1", "")
                score = 0
                if re.search(kubun_kw, cover):
                    score += 3
                if yr_pat and yr_pat.search(cover):
                    score += 4
                if season and season in cover:
                    score += 2
                if "午後" in q_label and "午後" in cover:
                    score += 2
                if "午後Ⅱ" in q_label or "午後II" in q_label:
                    if re.search(r"午後\s*(Ⅱ|II|2)", cover):
                        score += 2
                elif "午後Ⅰ" in q_label or "午後I" in q_label:
                    if re.search(r"午後\s*(Ⅰ|I|1)(?![IⅠ])", cover):
                        score += 2
                first_page = ocr_pages.get(str(start_i), "")
                if q_num_pat and q_num_pat.search(first_page[:400]):
                    score += 3
                # Boost if problem title keywords appear
                title = row.get("title", "").strip()
                if title and len(title) >= 3 and title[:4] in first_page:
                    score += 3
                if score > best_score:
                    best_score = score
                    best_text = "\n\n".join(
                        f"--- [OCR p.{i + 1}] ---\n{ocr_pages.get(str(i), '').strip()}"
                        for i in range(start_i, end_i + 1)
                    )

            if best_score >= 10 and best_text:
                body_text = best_text
                source_kind = f"ocr(score={best_score})"
                ocr_hits += 1
            else:
                source_kind = f"missing_ocr(best={best_score})"
                missing_body += 1
        else:
            text_hits += 1

        content = (
            f"# #{int(rnum):03d} | {ch} | {row['kubun']} | {row['period']} | {row['question']} | {row['title']}\n"
            f"source_body: {source_kind}\n"
            f"pages: {pages_meta}\n\n"
            f"=== 問題本文 ===\n{body_text.strip()}\n\n"
            f"=== 解答例・採点講評 (pdftotext) ===\n{tail_text.strip()}\n"
        )
        out_txt.write_text(content, encoding="utf-8")
        exported += 1

    print(
        f"exported={exported} | text_body={text_hits} | ocr_matched={ocr_hits} | missing_body={missing_body}"
    )
    print(f"output_dir={args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
