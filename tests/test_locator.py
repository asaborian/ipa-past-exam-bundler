"""locator のページ範囲解析（純関数部分）のテスト。

ネットワーク・実PDF・tesseract を使わず、テキスト入力に対する
現在（＝意図された）挙動を固定する。
"""

import hashlib
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pypdf import PdfWriter

from ipa_bundler import locator as locator_module
from ipa_bundler.locator import (
    _LOCATION_CACHE_VERSION,
    Location,
    _clean_headings,
    _is_answer_key_page,
    _is_appendix_start,
    _is_question_list_page,
    _locate_question_uncached,
    _missing_between,
    _is_trailing_page,
    headings_from_texts,
    locate_question,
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

    def test_question_list_page_is_skipped(self):
        texts = ["【問題一覧】\n問1\n問2", "問1\n本文"]
        self.assertEqual(headings_from_texts(texts), [(1, 1)])

    def test_question_list_marker_only_counts_near_top(self):
        self.assertTrue(_is_question_list_page("(問題一覧\n表の続き"))
        late = "\n".join([f"行{i}" for i in range(10)] + ["問題一覧"])
        self.assertFalse(_is_question_list_page(late))

    def test_question_list_ocr_misreadings(self):
        # OCRで「問題一覧」が崩れた一覧ページも一覧として扱う
        self.assertTrue(_is_question_list_page("(則是一覧\n@問1 (必須)"))
        self.assertTrue(
            _is_question_list_page("(問題一時\n問1, 問2 (12 問中1問選択)")
        )
        self.assertTrue(_is_question_list_page("(瑞天一覧\n@問8 (必須)"))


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

    def test_question_list_page_has_no_headings(self):
        self.assertEqual(
            ocr_headings("問題一覧\n@問1 (必須問題)\n問1"), []
        )
        self.assertEqual(ocr_headings("問 題 一 覧\n問2"), [])

    def test_only_first_lines_are_scanned(self):
        text = "\n".join(["a", "b", "c", "d", "e", "問2"])
        self.assertEqual(ocr_headings(text), [])
        self.assertEqual(ocr_headings("a\nb\n問2"), [(2, "問", 2)])

    def test_double_digit_question_number(self):
        self.assertEqual(ocr_headings("問10 本文"), [(10, "問", 0)])
        self.assertEqual(ocr_headings("問12"), [(12, "問", 0)])
        # 誤読を含む2桁番号も桁ごとに置換する
        self.assertEqual(ocr_headings("問l0"), [(10, "問", 0)])
        self.assertEqual(ocr_headings("問]1"), [(11, "問", 0)])

    def test_misread_first_char_with_reading_phrase(self):
        # 実際の冊子OCRで起きた「問」の誤読。見出し特有の言い回しで拾う
        self.assertEqual(
            ocr_headings("則2 ソフトウェアの脆弱性への対応に関する次の記述を読んで"),
            [(2, "則", 0)],
        )
        self.assertEqual(
            ocr_headings("剛6 スケジュール管理に関する次の記述を読んで"),
            [(6, "剛", 0)],
        )
        self.assertEqual(
            ocr_headings("岡9 次のCプログラムの説明及びプログラムを読んで"),
            [(9, "岡", 0)],
        )
        self.assertEqual(
            ocr_headings("問1 画像データに関する次の記述を読んれで"),
            [(1, "問", 0)],
        )

    def test_body_line_is_not_a_loose_heading(self):
        self.assertEqual(ocr_headings("設問1 [脆弱性の評価] について答えよ"), [])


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


class CleanHeadingsTests(unittest.TestCase):
    def test_drops_headings_before_first_question_one(self):
        heads = [(0, 2, "問", 2), (1, 1, "問", 0), (2, 2, "問", 0)]
        self.assertEqual(
            _clean_headings(heads), [(1, 1, "問", 0), (2, 2, "問", 0)]
        )

    def test_drops_split_false_heading_on_same_page(self):
        # 「問9 …設問」と改行された「問1」を落とす
        heads = [(0, 1, "問", 0), (5, 9, "問", 0), (5, 1, "問", 1), (6, 10, "問", 0)]
        self.assertEqual(
            _clean_headings(heads),
            [(0, 1, "問", 0), (5, 9, "問", 0), (6, 10, "問", 0)],
        )

    def test_keeps_increasing_headings_on_shared_page(self):
        heads = [(0, 1), (0, 2), (1, 3), (1, 4)]
        self.assertEqual(_clean_headings(heads), heads)

    def test_missing_between(self):
        heads = [(0, 1), (3, 2), (8, 4)]
        self.assertEqual(_missing_between(heads, 2, 4), [3])
        self.assertEqual(_missing_between(heads, 1, 2), [])
        self.assertEqual(_missing_between(heads, 4, None), [])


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

    def test_appendix_block_after_last_question_is_trimmed(self):
        # 最終問の後ろの付録は、メモ・注意書きより前に来る。
        # 末尾から順に見るだけでは付録内部で止まってしまう。
        self.assertTrue(_is_appendix_start("プログラム言語 Perl の用例・解説"))
        texts = [
            "問4 本文",
            "設問1 本文中の下線1について答えよ",
            "プログラム言語 Perl の用例・解説",
            "検索・置換関数の解説",
            "退室について 監督員の指示",
        ]
        kept, removed = trim_trailing_pages([0, 1, 2, 3, 4], texts, LOGGER, "問4")
        self.assertEqual(kept, [0, 1])
        self.assertEqual(removed, 3)

    def test_appendix_mention_inside_question_is_not_trimmed(self):
        # 「付録は末尾を参照」の参照箇所は、後ろに設問が続くため切らない
        texts = [
            "問11 次のプログラムを読んで",
            "(Java プログラムで使用する API の説明は、この冊子の末尾を参照してください)",
            "設問1 プログラム中の空欄に答えよ",
        ]
        kept, removed = trim_trailing_pages([0, 1, 2], texts, LOGGER, "問11")
        self.assertEqual(kept, [0, 1, 2])
        self.assertEqual(removed, 0)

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

    def test_shared_suffix(self):
        loc = Location(
            pages=[1], method="text", confidence="high", shared=[3, 4]
        )
        self.assertEqual(loc.detail, "2-2 (同一頁に問3,4も含む)")


class LocateQuestionCacheTests(unittest.TestCase):
    def test_cache_file_uses_version_and_is_reused(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            cache_dir = td_path / "locations"
            expected = Location(pages=[0], method="text", confidence="high")
            kwargs = dict(
                ocr_dpi=110,
                location_cache_dir=cache_dir,
                jobs=3,
            )
            with mock.patch(
                "ipa_bundler.locator._locate_question_uncached",
                return_value=expected,
            ) as uncached:
                first = locate_question(
                    pdf, 10, None, LOGGER, td_path / "ocr", **kwargs
                )
                second = locate_question(
                    pdf, 10, None, LOGGER, td_path / "ocr", **kwargs
                )

            self.assertEqual(first.pages, [0])
            self.assertEqual(second.pages, [0])
            self.assertEqual(uncached.call_count, 1)
            self.assertEqual(uncached.call_args.kwargs["jobs"], 3)
            names = [p.name for p in cache_dir.glob("*.json")]
            self.assertEqual(len(names), 1)
            self.assertIn("_q10_", names[0])
            self.assertIn(f"_v{_LOCATION_CACHE_VERSION}.json", names[0])


class OcrEarlyExitTests(unittest.TestCase):
    def test_stops_ocr_after_next_heading(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            for _ in range(8):
                writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            page_texts = {
                0: "問1", 1: "本文", 2: "問2", 3: "本文",
                4: "本文", 5: "問3", 6: "本文", 7: "本文",
            }
            processed: list[int] = []

            def fake_ocr(pdf_path, cache_dir, dpi, logger, workers=1, stop_after=None):
                texts = [""] * 8
                for i in range(8):
                    processed.append(i)
                    texts[i] = page_texts[i]
                    if stop_after is not None and stop_after(i, texts[i]):
                        break
                return texts

            with mock.patch.object(
                locator_module, "tesseract_command", return_value="fake"
            ), mock.patch.object(locator_module, "ocr_page_texts", fake_ocr):
                loc = _locate_question_uncached(
                    pdf, 2, None, LOGGER, td_path / "ocr"
                )

            # 問3 の見出し(5ページ)を見た時点で停止し、残りはOCRしない
            self.assertEqual(processed, [0, 1, 2, 3, 4, 5])
            self.assertEqual(loc.pages, [2, 3, 4])
            self.assertEqual((loc.method, loc.confidence), ("ocr", "high"))


    def test_question_list_page_is_not_a_heading(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            for _ in range(6):
                writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            page_texts = ["問題一覧\n問2", "問1", "本文", "問2", "本文", "問3"]
            processed: list[int] = []

            def fake_ocr(pdf_path, cache_dir, dpi, logger, workers=1, stop_after=None):
                texts = [""] * 6
                for i in range(6):
                    processed.append(i)
                    texts[i] = page_texts[i]
                    if stop_after is not None and stop_after(i, texts[i]):
                        break
                return texts

            with mock.patch.object(
                locator_module, "tesseract_command", return_value="fake"
            ), mock.patch.object(locator_module, "ocr_page_texts", fake_ocr):
                loc = _locate_question_uncached(
                    pdf, 2, None, LOGGER, td_path / "ocr"
                )

            self.assertEqual(processed, [0, 1, 2, 3, 4, 5])
            self.assertEqual(loc.pages, [3, 4])
            self.assertEqual((loc.method, loc.confidence), ("ocr", "high"))

    def test_cached_ocr_range_without_tesseract(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            for _ in range(4):
                writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            # tesseract が無くても、温まったOCRキャッシュだけで判定する
            ocr_dir = td_path / "ocr"
            ocr_dir.mkdir()
            digest = hashlib.sha256(pdf.read_bytes()).hexdigest()[:16]
            (ocr_dir / f"{digest}_d110.json").write_text(
                json.dumps(
                    {"0": "問1", "1": "本文", "2": "問2", "3": "本文"},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            def fail_ocr(*args, **kwargs):  # pragma: no cover - 呼ばれないこと
                raise AssertionError("OCRを実行してはいけない")

            with mock.patch.object(
                locator_module, "tesseract_command", return_value=None
            ), mock.patch.object(locator_module, "ocr_page_texts", fail_ocr):
                loc = _locate_question_uncached(
                    pdf, 1, None, LOGGER, ocr_dir
                )

            self.assertEqual(loc.pages, [0, 1])
            self.assertEqual((loc.method, loc.confidence), ("ocr", "high"))

    def test_missing_next_heading_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            for _ in range(7):
                writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            # 問3の見出しがOCRで読めていない: 問2の末尾に問3が
            # 含まれうるため、範囲を出す一方で要確認にする。
            page_texts = {
                0: "問1", 1: "本文", 2: "問2", 3: "本文",
                4: "本文の続き", 5: "本文", 6: "問4",
            }

            def fake_ocr(pdf_path, cache_dir, dpi, logger, workers=1, stop_after=None):
                return [page_texts[i] for i in range(7)]

            with mock.patch.object(
                locator_module, "tesseract_command", return_value="fake"
            ), mock.patch.object(locator_module, "ocr_page_texts", fake_ocr):
                loc = _locate_question_uncached(
                    pdf, 2, None, LOGGER, td_path / "ocr"
                )

            self.assertEqual(loc.pages, [2, 3, 4, 5])
            self.assertEqual(loc.confidence, "low")
            self.assertIn("問3", loc.review)

    def test_misread_next_heading_bounds_the_range(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pdf = td_path / "sample.pdf"
            writer = PdfWriter()
            for _ in range(6):
                writer.add_blank_page(595, 842)
            with pdf.open("wb") as fh:
                writer.write(fh)

            page_texts = {
                0: "問1", 1: "本文",
                2: "則2 ソフトウェアに関する次の記述を読んで",
                3: "本文", 4: "問3", 5: "本文",
            }

            def fake_ocr(pdf_path, cache_dir, dpi, logger, workers=1, stop_after=None):
                return [page_texts[i] for i in range(6)]

            with mock.patch.object(
                locator_module, "tesseract_command", return_value="fake"
            ), mock.patch.object(locator_module, "ocr_page_texts", fake_ocr):
                loc = _locate_question_uncached(
                    pdf, 1, None, LOGGER, td_path / "ocr"
                )

            self.assertEqual(loc.pages, [0, 1])
            self.assertEqual(loc.confidence, "high")

            with mock.patch.object(
                locator_module, "tesseract_command", return_value="fake"
            ), mock.patch.object(locator_module, "ocr_page_texts", fake_ocr):
                loc2 = _locate_question_uncached(
                    pdf, 2, None, LOGGER, td_path / "ocr"
                )

            self.assertEqual(loc2.pages, [2, 3])
            self.assertEqual(loc2.confidence, "low")


if __name__ == "__main__":
    unittest.main()
