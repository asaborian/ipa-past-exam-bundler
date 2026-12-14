"""`ipa_site.py` の年度表記の解釈・CBT移行の判定・PDFリンク探索のテスト。

PDFリンク探索では、本物のIPAサイトの代わりに小さなHTMLを手作りして使います。
"""

import tempfile
import unittest
from pathlib import Path

from ipa_bundler import ipa_site
from ipa_bundler.errors import FetchError, SkipRecord
from ipa_bundler.ipa_site import (
    _label_to_kind,
    check_cbt_move,
    find_pdf_urls,
    parse_period,
)


class ParsePeriodTests(unittest.TestCase):
    """`令和6年春` のような表記を年度ページの識別子に直せるかのテスト。"""

    def test_reiwa_spring_and_autumn(self):
        self.assertEqual(parse_period("令和6年春"), ("2024r06", "haru"))
        self.assertEqual(parse_period("令和6年秋"), ("2024r06", "aki"))

    def test_reiwa_gannen_uses_h31_slug(self):
        self.assertEqual(parse_period("令和元年春"), ("2019h31", "haru"))
        self.assertEqual(parse_period("令和元年秋"), ("2019h31", "aki"))

    def test_heisei23_spring_is_special_exam(self):
        # 春期は中止され、特別試験として実施された。
        self.assertEqual(parse_period("平成23年春"), ("2011h23", "special"))

    def test_heisei23_autumn_is_regular_aki(self):
        self.assertEqual(parse_period("平成23年秋"), ("2011h23", "aki"))

    def test_heisei21_is_oldest_supported(self):
        self.assertEqual(parse_period("平成21年秋"), ("2009h21", "aki"))

    def test_reiwa2_october_exam(self):
        self.assertEqual(parse_period("令和2年10月"), ("2020r02", "oct"))

    def test_heisei20_and_earlier_are_skipped(self):
        with self.assertRaises(SkipRecord):
            parse_period("平成20年春")
        with self.assertRaises(SkipRecord):
            parse_period("平成19年秋")

    def test_unknown_formats_are_skipped(self):
        for value in ("", "2024春", "令和6年度春", "令和6年冬"):
            with self.subTest(value=value):
                with self.assertRaises(SkipRecord):
                    parse_period(value)


class CheckCbtMoveTests(unittest.TestCase):
    """令和5年度以降の FE/SG だけを対象外として扱うかのテスト。"""

    def test_fe_sg_from_reiwa5_are_skipped(self):
        for kubun in ("FE", "SG"):
            with self.subTest(kubun=kubun):
                with self.assertRaises(SkipRecord):
                    check_cbt_move(kubun, "令和5年春")
                with self.assertRaises(SkipRecord):
                    check_cbt_move(kubun, "令和7年秋")

    def test_fe_before_reiwa5_is_allowed(self):
        check_cbt_move("FE", "令和4年秋")  # 例外なし
        check_cbt_move("FE", "令和元年春")
        check_cbt_move("SG", "平成31年春")

    def test_other_kubun_from_reiwa5_is_allowed(self):
        check_cbt_move("SC", "令和6年春")
        check_cbt_move("AP", "令和5年秋")


class LabelToKindTests(unittest.TestCase):
    """リンクの文字（問題冊子など）を内部コード（`qs` など）に直せるかのテスト。"""

    def test_known_labels(self):
        self.assertEqual(_label_to_kind("問題冊子"), "qs")
        self.assertEqual(_label_to_kind("午後Ⅰ問題冊子"), "qs")
        self.assertEqual(_label_to_kind("解答例"), "ans")
        self.assertEqual(_label_to_kind("採点講評"), "cmnt")

    def test_unknown_label(self):
        self.assertIsNone(_label_to_kind("出題趣旨"))
        self.assertIsNone(_label_to_kind(""))


class _FakeFetcher:
    """HTML取得の偽物。指定したHTML文字列を一時ファイルに書いて返します。"""

    def __init__(self, html: str, td: str):
        self.html = html
        self.path = Path(td) / "page.html"

    def get(self, url, subdir, ext):
        self.path.write_text(self.html, encoding="utf-8")
        return self.path


class FindPdfUrlsTests(unittest.TestCase):
    """手作りHTMLから対象のPDFリンクを探せるか、見つからないときはエラーになるかのテスト。"""

    def setUp(self):
        ipa_site._LINK_CACHE.clear()

    def _find(self, html: str, td: str, kubun="SC", season="haru", slug="test2024"):
        return find_pdf_urls(_FakeFetcher(html, td), slug, season, kubun, "午後")

    def test_finds_pdf_urls_in_season_section(self):
        html = """<html><body>
        <h3>2024年春期</h3>
        <h4>高度情報処理技術者（SC）</h4>
        <dl><dt>午後</dt><dd>
          <a href="qs.pdf">問題冊子</a>
          <a href="ans.pdf">解答例</a>
          <a href="cmnt.pdf">採点講評</a>
        </dd></dl>
        <h3>2024年秋期</h3>
        </body></html>"""
        with tempfile.TemporaryDirectory() as td:
            links = self._find(html, td)
        base = "https://www.ipa.go.jp/shiken/mondai-kaiotu/"
        self.assertEqual(
            links,
            {"qs": base + "qs.pdf", "ans": base + "ans.pdf", "cmnt": base + "cmnt.pdf"},
        )

    def test_not_found_is_fetch_error_not_skip(self):
        # 対象外スキップではなくエラーとして表面化させる
        # （サイト構造の変更や区分コードの誤りに気づけるように）。
        cases = {
            "season section missing": (
                "<h3>2024年秋期</h3><h4>x（SC）</h4>", "SC", "haru"
            ),
            "kubun missing": (
                "<h3>2024年春期</h3><h4>x（AP）</h4>"
                "<dl><dt>午後</dt><dd><a href='q.pdf'>問題冊子</a></dd></dl>",
                "SC", "haru",
            ),
        }
        for name, (html, kubun, season) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                with self.assertRaises(FetchError):
                    self._find(html, td, kubun=kubun, season=season)


if __name__ == "__main__":
    unittest.main()
