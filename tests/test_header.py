"""header のヘッダ文字列・省略・オーバーレイ生成のテスト。"""

import unittest

from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.cidfonts import UnicodeCIDFont

from ipa_bundler.header import A4_H, A4_W, HeaderSpec, _fit, make_overlay

FONT = "HeiseiKakuGo-W5"


def setUpModule():
    try:
        registerFont(UnicodeCIDFont(FONT))
    except Exception:  # noqa: BLE001 - 登録済みの場合など
        pass


class HeaderSpecTests(unittest.TestCase):
    def test_text_format(self):
        spec = HeaderSpec(
            row=31,
            kubun="SC",
            period="令和6年春",
            question="午後 問1",
            title="クラウド移行",
        )
        self.assertEqual(
            spec.text(), "#31 | SC | 令和6年春 | 午後 問1 | クラウド移行"
        )


class FitTests(unittest.TestCase):
    def test_short_text_unchanged(self):
        self.assertEqual(_fit("短い文", FONT, 8, 500), "短い文")

    def test_long_text_truncated_with_ellipsis(self):
        fitted = _fit("あ" * 200, FONT, 8, 100)
        self.assertTrue(fitted.endswith("…"))
        self.assertLessEqual(stringWidth(fitted, FONT, 8), 100)


class MakeOverlayTests(unittest.TestCase):
    def test_overlay_is_single_a4_page(self):
        spec = HeaderSpec(
            row=1, kubun="SC", period="令和6年春",
            question="午後 問1", title="題名",
        )
        overlay = make_overlay(spec, band=14.0, margin=22.68, font=FONT, size=8.0)
        self.assertIsInstance(overlay, PdfReader)
        self.assertEqual(len(overlay.pages), 1)
        page = overlay.pages[0]
        self.assertAlmostEqual(float(page.mediabox.width), A4_W, places=1)
        self.assertAlmostEqual(float(page.mediabox.height), A4_H, places=1)


if __name__ == "__main__":
    unittest.main()
