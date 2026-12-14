"""`header.py` のヘッダ文字列・長そうな文字の省略・重ね用ページ生成のテスト。

フォントは reportlab 内蔵のCIDフォントを使い、実ファイルのフォントは要りません。
"""

import unittest

from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.cidfonts import UnicodeCIDFont

from ipa_bundler.header import A4_H, A4_W, HeaderSpec, _fit, make_overlay

FONT = "HeiseiKakuGo-W5"


def setUpModule():
    """モジュール全体で一度だけ、内蔵CIDフォントを登録する準備。"""
    try:
        registerFont(UnicodeCIDFont(FONT))
    except Exception:  # noqa: BLE001 - 登録済みの場合など
        pass


class HeaderSpecTests(unittest.TestCase):
    """ヘッダ文字列の形（例: `#31 | SC | ...`）を確かめるテスト。"""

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
    """長い文字を幅に合わせて `…` で省略する処理のテスト。"""

    def test_short_text_unchanged(self):
        self.assertEqual(_fit("短い文", FONT, 8, 500), "短い文")

    def test_long_text_truncated_with_ellipsis(self):
        fitted = _fit("あ" * 200, FONT, 8, 100)
        self.assertTrue(fitted.endswith("…"))
        self.assertLessEqual(stringWidth(fitted, FONT, 8), 100)


class MakeOverlayTests(unittest.TestCase):
    """ヘッダだけを描いた重ね用ページ（オーバーレイ）がA4・1ページになるかのテスト。"""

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
