"""locator のページ範囲解析（純関数部分）のテスト。

ネットワーク・実PDF・tesseract を使わず、テキスト入力に対する
現在（＝意図された）挙動を固定する。
"""

import logging
import unittest
from unittest import mock

from ipa_bundler.locator import (
    Location,
    _is_answer_key_page,
    _is_trailing_page,
    headings_from_texts,
    ocr_headings,
    parse_page_range,
    prepend_answer_key,
    range_from_headings,
    trim_trailing_pages,
)

LOGGER = logging.getLogger("test")


class ParsePageRangeTests(unittest.TestCase):
    def test_none_and_empty_mean_all_pages(self):
        self.assertEqual(parse_page_range(None, 4), [0, 1, 2, 3])
        self.assertEqual(parse_page_range("", 4), [0, 1, 2, 3])

    def test_range_and_single_and_list(self):
        self.assertEqual(parse_page_range("3-6", 10), [2, 3, 4, 5])
        self.assertEqual(parse_page_range("7", 10), [6])
        self.assertEqual(parse_page_range("3-6,9", 10), [2, 3, 4, 5, 8])

    def test_out_of_range_is_clamped(self):
        self.assertEqual(parse_page_range("0-3", 10), [0, 1, 2])
        self.assertEqual(parse_page_range("9-99", 10), [8, 9])

    def test_duplicates_removed_and_sorted(self):
        self.assertEqual(parse_page_range("3,3,1-2", 10), [0, 1, 2])

    def test_empty_result_falls_back_to_all_pages(self):
        # 現挙動の固定: 範囲が空・範囲外のみの場合も全ページになる。
        self.assertEqual(parse_page_range("99", 3), [0, 1, 2])
        self.assertEqual(parse_page_range("5-2", 3), [0, 1, 2])

    def test_invalid_text_raises_value_error(self):
        with self.assertRaises(ValueError):
            parse_page_range("x", 10)


class HeadingsFromTextsTests(unittest.TestCase):
    def test_exact_heading_lines_only(self):
        texts = ["表紙\n問1\n問題文", "問2 問題文\n問2"]
        self.assertEqual(headings_from_texts(texts), [(0, 1), (1, 2)])

    def test_fullwidth_digit_is_normalized(self):
        self.assertEqual(headings_from_texts(["問１"]), [(0, 1)])

    def test_duplicates_are_deduplicated(self):
        self.assertEqual(headings_from_texts(["問1\n問1"]), [(0, 1)])

    def test_no_headings(self):
        self.assertEqual(headings_from_texts(["", "本文だけ"]), [])


class OcrHeadingsTests(unittest.TestCase):
    def test_reads_question_number(self):
        self.assertEqual(ocr_headings("問2 本文"), [(2, "問", 0)])
        self.assertEqual(ocr_headings("問 2"), [(2, "問", 0)])
        self.assertEqual(ocr_headings("問２"), [(2, "問", 0)])

    def test_common_misreadings(self):
        self.assertEqual(ocr_headings("間2"), [(2, "間", 0)])
        self.assertEqual(ocr_headings("癌3"), [(3, "癌", 0)])
        self.assertEqual(ocr_headings("問]"), [(1, "問", 0)])
        self.assertEqual(ocr_headings("問l"), [(1, "問", 0)])
        self.assertEqual(ocr_headings("問I"), [(1, "問", 0)])

    def test_only_first_lines_are_scanned(self):
        text = "\n".join(["a", "b", "c", "d", "e", "問2"])
        self.assertEqual(ocr_headings(text), [])
        self.assertEqual(ocr_headings("a\nb\n問2"), [(2, "問", 2)])

    @unittest.expectedFailure
    def test_double_digit_question_number(self):
        # 既知の問題: 現在は 問10 を「問1」と誤判定する (1文字だけ読むため)。
        # 修正時にこのマーカーを外すこと。
        self.assertEqual(ocr_headings("問10 本文"), [(10, "問", 0)])
        self.assertEqual(ocr_headings("問12"), [(12, "問", 0)])


class RangeFromHeadingsTests(unittest.TestCase):
    HEADINGS = [(0, 1), (2, 2), (5, 3)]

    def test_until_next_question(self):
        self.assertEqual(range_from_headings(self.HEADINGS, 2, 7), [2, 3, 4])

    def test_last_question_until_end(self):
        self.assertEqual(range_from_headings(self.HEADINGS, 3, 7), [5, 6])

    def test_missing_question_returns_none(self):
        self.assertIsNone(range_from_headings(self.HEADINGS, 4, 7))

    def test_first_duplicate_start_wins(self):
        # 同じ問番号の重複見出しは境界として扱わず、次の別番号の直前まで。
        headings = [(1, 2), (3, 2), (4, 3)]
        self.assertEqual(range_from_headings(headings, 2, 6), [1, 2, 3])


class TrailingPageTests(unittest.TestCase):
    def test_memo_sheet_is_trailing(self):
        self.assertTrue(_is_trailing_page("メモ用紙"))
        self.assertTrue(_is_trailing_page("メ モ 用 紙"))

    def test_two_markers_are_trailing_but_one_is_not(self):
        self.assertTrue(_is_trailing_page("退室について 監督員の指示"))
        self.assertFalse(_is_trailing_page("退室についてのみ触れた本文"))

    def test_body_text_is_not_trailing(self):
        self.assertFalse(_is_trailing_page("問1 次の記述を読んで答えなさい"))

    def test_trim_removes_only_trailing_suffix(self):
        texts = ["本文", "メモ用紙", "退室 監督"]
        kept, removed = trim_trailing_pages([0, 1, 2], texts, LOGGER, "問1")
        self.assertEqual(kept, [0])
        self.assertEqual(removed, 2)

    def test_trim_stops_at_non_trailing_and_keeps_one_page(self):
        texts = ["メモ用紙", "本文", "メモ用紙"]
        kept, removed = trim_trailing_pages([0, 1, 2], texts, LOGGER, "問1")
        self.assertEqual(kept, [0, 1])
        self.assertEqual(removed, 1)

        kept, removed = trim_trailing_pages([0], ["メモ用紙"], LOGGER, "問1")
        self.assertEqual(kept, [0])
        self.assertEqual(removed, 0)


class AnswerKeyTests(unittest.TestCase):
    def test_answer_key_page_detection(self):
        self.assertTrue(_is_answer_key_page("問番号 正解"))
        self.assertTrue(_is_answer_key_page("正解 問問問"))
        self.assertFalse(_is_answer_key_page("正解は次のとおりです"))

    def test_prepends_consecutive_key_pages_from_first_page(self):
        texts = ["問番号 正解", "問番号 正解 続き", "出題趣旨", "問1 の趣旨"]
        with mock.patch.object(LOGGER, "info"):
            pages, key_pages = prepend_answer_key([3], texts, 1, LOGGER)
        self.assertEqual(pages, [0, 1, 3])
        self.assertEqual(key_pages, [0, 1])

    def test_no_key_page_means_no_change(self):
        texts = ["出題趣旨", "問1 の趣旨"]
        self.assertEqual(prepend_answer_key([1], texts, 1, LOGGER), ([1], []))


class LocationDetailTests(unittest.TestCase):
    def test_plain_range(self):
        loc = Location(pages=[2, 3, 4], method="text", confidence="high")
        self.assertEqual(loc.detail, "3-5")

    def test_empty_range(self):
        loc = Location(pages=[], method="text", confidence="high")
        self.assertEqual(loc.detail, "0ページ")

    def test_trimmed_suffix(self):
        loc = Location(
            pages=[2, 3], method="ocr", confidence="high", trimmed=2
        )
        self.assertEqual(loc.detail, "3-4 (末尾2頁除外)")

    def test_key_pages_suffix(self):
        loc = Location(
            pages=[0, 2, 3], method="text", confidence="high", key_pages=[0]
        )
        self.assertEqual(loc.detail, "1-4 (+正解表p1)")


if __name__ == "__main__":
    unittest.main()
