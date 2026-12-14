"""`outputs.py` のファイル名作り・レポート書き出し・結合PDF書き出しのテスト。"""

import csv
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pypdf import PdfReader, PdfWriter

from ipa_bundler.outputs import (
    Result,
    chapter_filename,
    finalize_bundle,
    safe_filename,
    write_report,
)

LOGGER = logging.getLogger("test")


class SafeFilenameTests(unittest.TestCase):
    """個別PDFのファイル名（例: `007_SC_令和6年春_午後I_問3.pdf`）のテスト。"""

    def test_basic_name(self):
        record = {"試験区分": "SC", "出題年度期": "令和6年春"}
        self.assertEqual(
            safe_filename(7, record, "午後Ⅰ", 3),
            "007_SC_令和6年春_午後I_問3.pdf",
        )

    def test_part_ii_and_spaces(self):
        record = {"試験区分": "AP", "出題年度期": "令和5年秋"}
        self.assertEqual(
            safe_filename(108, record, "午後Ⅱ", 1),
            "108_AP_令和5年秋_午後II_問1.pdf",
        )


class ChapterFilenameTests(unittest.TestCase):
    """章別PDFのファイル名と、ファイル名に使えない文字の置き換えのテスト。"""

    def test_basic_name(self):
        self.assertEqual(
            chapter_filename("第1章", "認証とアクセスコントロール"),
            "第1章_認証とアクセスコントロール.pdf",
        )

    def test_illegal_characters_are_replaced(self):
        self.assertEqual(chapter_filename("第1章", 'a/b:c*d?e'), "第1章_a_b_c_d_e.pdf")


class WriteReportTests(unittest.TestCase):
    """`report.csv` に書いて、もう一度読み直せるか（往復できるか）のテスト。"""

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "report.csv"
            rows = [
                Result(
                    row=1,
                    kubun="SC",
                    period="令和6年春",
                    question="午後 問1",
                    title="題名",
                    status="ok",
                    output="records/001.pdf",
                    pages="過去問題=1-3",
                    detection="過去問題=text(high)",
                ),
                Result(
                    row=2,
                    kubun="SV",
                    period="平成19年春",
                    question="午後Ⅰ 問1",
                    title="旧題名",
                    status="skip",
                    reason="対象外",
                ),
            ]
            write_report(path, rows)

            with path.open(encoding="utf-8-sig", newline="") as fh:
                read_back = list(csv.DictReader(fh))
            self.assertEqual(len(read_back), 2)
            self.assertEqual(read_back[0]["status"], "ok")
            self.assertEqual(read_back[0]["output"], "records/001.pdf")
            self.assertEqual(read_back[1]["status"], "skip")
            self.assertEqual(read_back[1]["reason"], "対象外")


class FinalizeBundleTests(unittest.TestCase):
    """ページが0件のときは空のPDFを作らないこと等のテスト。"""

    def test_empty_writer_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bundled.pdf"
            args = SimpleNamespace(output_dir=Path(td))
            self.assertFalse(
                finalize_bundle(PdfWriter(), args, LOGGER, "", path)
            )
            self.assertFalse(path.exists())

    def test_writer_with_pages_is_written(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bundled.pdf"
            writer = PdfWriter()
            writer.add_blank_page(595, 842)
            args = SimpleNamespace(output_dir=Path(td))
            with mock.patch.object(LOGGER, "info"):
                self.assertTrue(finalize_bundle(writer, args, LOGGER, "", path))
            self.assertEqual(len(PdfReader(str(path)).pages), 1)


if __name__ == "__main__":
    unittest.main()
