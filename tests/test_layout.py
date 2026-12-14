"""`layout.py` のA4化（生成PDFで確認する処理）のテスト。

白紙PDFをプログラムで作り、それがA4縦・回転なし・ヘッダ付きになるか確認します。
実PDFやネットワークは使いません。
"""

import io
import logging
import unittest

from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfmetrics import registerFont

from ipa_bundler.header import HeaderSpec
from ipa_bundler.layout import A4_H, A4_W, apply_print_layout

LOGGER = logging.getLogger("test")


def setUpModule():
    """モジュール全体で一度だけ、内蔵CIDフォントを登録する準備。"""
    try:
        registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    except Exception:  # noqa: BLE001 - 登録済みの場合など
        pass


class ApplyPrintLayoutTests(unittest.TestCase):
    """いろいろな大きさ・向きのページがすべてA4縦になるか、ヘッダが付くかのテスト。"""

    def test_all_pages_become_a4_portrait_without_rotation(self):
        writer = PdfWriter()
        writer.add_blank_page(516, 729)  # B5程度
        writer.add_blank_page(1191, 1684)  # A4 の約2倍
        rotated = writer.add_blank_page(842, 595)
        rotated.rotation = 90

        drawn = apply_print_layout(writer, [], LOGGER, font="")

        self.assertEqual(drawn, 0)
        for page in writer.pages:
            self.assertAlmostEqual(float(page.mediabox.width), A4_W, places=2)
            self.assertAlmostEqual(float(page.mediabox.height), A4_H, places=2)
            self.assertEqual(page.rotation, 0)


    def test_header_overlay_is_reused_for_all_pages(self):
        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(516, 729)
        spec = HeaderSpec(
            row=1, kubun="SC", period="令和6年春",
            question="午後 問1", title="ABC123",
        )

        drawn = apply_print_layout(
            writer, [(0, 2, spec)], LOGGER, "HeiseiKakuGo-W5"
        )

        self.assertEqual(drawn, 3)
        buf = io.BytesIO()
        writer.write(buf)
        buf.seek(0)
        reader = PdfReader(buf)
        for page in reader.pages:
            self.assertIn("ABC123", page.extract_text() or "")


if __name__ == "__main__":
    unittest.main()
