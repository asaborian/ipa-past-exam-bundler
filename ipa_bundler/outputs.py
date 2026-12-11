#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ファイル名・レコード結果・PDF書き出し・レポートなど出力周りのユーティリティ。"""

from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from pypdf import PdfWriter


@dataclass
class Result:
    """1レコードの処理結果（report.csv の1行）。"""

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


def safe_filename(row: int, record: dict[str, str], bu: str, qnum: int) -> str:
    """個別PDFのファイル名を作る。"""
    period = re.sub(r"[^\w一-龥]", "", record["出題年度期"])
    bu_s = bu.replace("Ⅰ", "I").replace("Ⅱ", "II").replace(" ", "")
    return f"{row:03d}_{record['試験区分']}_{period}_{bu_s}_問{qnum}.pdf"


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
    """処理結果を report.csv に書き出す。"""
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
