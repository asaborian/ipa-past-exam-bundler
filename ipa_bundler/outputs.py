"""ファイル名・処理結果・PDF書き出し・レポートなど、出力まわりの小さな部品。

このファイルが扱うもの:

- `Result`: 1行分の処理結果（`report.csv` の1行にそのままなります）。
- `safe_filename` / `chapter_filename`: 出力PDFのファイル名作り。
- `finalize_bundle`: すでにレイアウト済みのページをPDFファイルとして書き出す。
- `write_report`: 処理結果の一覧を `report.csv` に書く。
"""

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
    """1レコードの処理結果（`report.csv` の1行）。

    Attributes:
        row: CSV の行番号。
        kubun / period / question / title: CSV の該当列の値そのまま。
        status: `"ok"`（成功）/ `"skip"`（対象外でスキップ）/ `"error"`（失敗）。
        reason: スキップやエラーの理由。成功時は空文字。
        output: 作られたPDFの相対パス（例: `"records/007_....pdf"`）。
        pages: 採用したページ範囲と判定方法をまとめた文字列。
        detection: 判定方法だけをまとめた文字列。
        review: 要確認の理由。空文字なら確認不要です。
    """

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
    """個別PDFのファイル名を作る。

    例: 行番号7、`SC`、`令和6年春`、`午後Ⅰ` 問3 の場合
        -> `007_SC_令和6年春_午後I_問3.pdf`

    ファイルシステムで困らないよう、次の掃除をします。

    - 年度期から記号や空白を取り除く（`令和6年春` のような漢字と数字は残します）
    - `Ⅰ` / `Ⅱ` を `I` / `II` に変え、空白を取り除く
    """
    period = re.sub(r"[^\w一-龥]", "", record["出題年度期"])
    bu_s = bu.replace("Ⅰ", "I").replace("Ⅱ", "II").replace(" ", "")
    return f"{row:03d}_{record['試験区分']}_{period}_{bu_s}_問{qnum}.pdf"


def chapter_filename(chapter: str, title: str) -> str:
    """章・章タイトルから章別PDFのファイル名を作る。

    例: `第1章` + `認証とアクセスコントロール`
        -> `第1章_認証とアクセスコントロール.pdf`

    ファイル名に使えない文字（`\\ / : * ? " < > |`）は `_` に置き換えます。
    """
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
    """すでにレイアウト済みのページを結合PDFとしてファイルに書き出す。

    Args:
        writer: 書き出す `PdfWriter`。
        args: コマンドライン引数のかたまり（この関数では `output_dir` を
              ログ表示用の相対パス計算にだけ使います）。
        logger: 経過を記録するロガー。
        font: ヘッダ用フォントの登録名。空文字なら「ヘッダなし」とログに出します。
        path: 書き出し先のパス。

    Returns:
        書き出したら `True`。ページが0件で何も書かなかった場合は `False` です
        （空の結合PDFは作りません）。
    """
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
    """処理結果を `report.csv` に書き出す。

    列の順番は `fields` で決まります。エンコーディングはBOM付きUTF-8
    （`utf-8-sig`）です。これは、Excelで開いても日本語が文字化けしないためです。
    列ごとの意味は DETAILS.md の「`report.csv` の読み方」を参照してください。
    """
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
