"""layout の A4 正規化（生成PDFでの確認）のテスト。"""

import logging
import unittest

from pypdf import PdfWriter

from ipa_bundler.layout import A4_H, A4_W, apply_print_layout

LOGGER = logging.getLogger("test")


class ApplyPrintLayoutTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
