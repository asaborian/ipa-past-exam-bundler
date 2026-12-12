"""ipa_site の年度表記解釈と CBT 移行判定のテスト。"""

import unittest

from ipa_bundler.errors import SkipRecord
from ipa_bundler.ipa_site import _label_to_kind, check_cbt_move, parse_period


class ParsePeriodTests(unittest.TestCase):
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
    def test_known_labels(self):
        self.assertEqual(_label_to_kind("問題冊子"), "qs")
        self.assertEqual(_label_to_kind("午後Ⅰ問題冊子"), "qs")
        self.assertEqual(_label_to_kind("解答例"), "ans")
        self.assertEqual(_label_to_kind("採点講評"), "cmnt")

    def test_unknown_label(self):
        self.assertIsNone(_label_to_kind("出題趣旨"))
        self.assertIsNone(_label_to_kind(""))


if __name__ == "__main__":
    unittest.main()
