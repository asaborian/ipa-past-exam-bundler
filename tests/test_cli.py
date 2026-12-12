"""cli の CSV/JSON 読み込み・問解釈・引数定義のテスト。"""

import logging
import tempfile
import unittest
from pathlib import Path

from ipa_bundler.cli import (
    _build_parser,
    _cleanup_old_outputs,
    _parse_question,
    load_page_overrides,
    load_rows,
    load_selection,
)
from ipa_bundler.errors import SkipRecord


class ParseQuestionTests(unittest.TestCase):
    def test_afternoon_parts(self):
        self.assertEqual(_parse_question("午後Ⅰ 問3"), ("午後Ⅰ", 3))
        self.assertEqual(_parse_question("午後Ⅱ 問1"), ("午後Ⅱ", 1))
        self.assertEqual(_parse_question("午後 問2"), ("午後", 2))

    def test_ascii_roman_numerals_are_normalized(self):
        self.assertEqual(_parse_question("午後I 問2"), ("午後Ⅰ", 2))
        self.assertEqual(_parse_question("午後II 問4"), ("午後Ⅱ", 4))

    def test_no_part_and_double_digit(self):
        self.assertEqual(_parse_question("問1"), ("", 1))
        self.assertEqual(_parse_question("午前 問10"), ("午前", 10))

    def test_unparseable_question_is_skipped(self):
        with self.assertRaises(SkipRecord):
            _parse_question("午後")
        with self.assertRaises(SkipRecord):
            _parse_question("")


class LoadSelectionTests(unittest.TestCase):
    def test_reads_rows(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "selection.json"
            path.write_text('{"rows": [1, 3, 3]}', encoding="utf-8")
            self.assertEqual(load_selection(path), {1, 3})

    def test_none_path_is_empty(self):
        self.assertEqual(load_selection(None), set())

    def test_missing_rows_key_is_empty(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "selection.json"
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(load_selection(path), set())


class LoadPageOverridesTests(unittest.TestCase):
    def _write(self, td: str, text: str) -> Path:
        path = Path(td) / "page_overrides.json"
        path.write_text(text, encoding="utf-8")
        return path

    def test_scalar_value_means_qs(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, '{"31": "3-12"}')
            self.assertEqual(load_page_overrides(path), {"31": {"qs": "3-12"}})

    def test_dict_value_is_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, '{"31": {"qs": "3-12", "ans": "1-2"}}')
            self.assertEqual(
                load_page_overrides(path),
                {"31": {"qs": "3-12", "ans": "1-2"}},
            )

    def test_underscore_comment_keys_are_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, '{"_note": "説明", "31": "3-12"}')
            self.assertEqual(load_page_overrides(path), {"31": {"qs": "3-12"}})

    def test_missing_file_and_none_are_empty(self):
        self.assertEqual(load_page_overrides(None), {})
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(load_page_overrides(Path(td) / "absent.json"), {})


class LoadRowsTests(unittest.TestCase):
    def test_reads_bom_csv(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "input.csv"
            path.write_text(
                "試験区分,問\nSC,午後Ⅰ 問1\nAP,午後 問2\n",
                encoding="utf-8-sig",
            )
            rows = load_rows(path)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["試験区分"], "SC")
            self.assertEqual(rows[1]["問"], "午後 問2")


class CleanupOldOutputsTests(unittest.TestCase):
    def _write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF-fake")
        return path

    def test_removes_stale_bundle_and_chapter_pdfs(self):
        # 対象行を変えて再実行したとき、前回実行の結合PDFが残って
        # 別々の実行結果が混ざらないこと（ツールが生成するファイルだけ消す）。
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            self._write(out / "records" / "017_SC_x.pdf")
            self._write(out / "bundled.pdf")
            self._write(out / "第1章_認証とアクセスコントロール.pdf")
            self._write(out / "第9章_運用時のセキュリティ.pdf")
            memo = self._write(out / "メモ.pdf")

            _cleanup_old_outputs(out, logging.getLogger("test"))

            self.assertEqual(list((out / "records").glob("*.pdf")), [])
            self.assertFalse((out / "bundled.pdf").exists())
            self.assertEqual(list(out.glob("第*.pdf")), [])
            self.assertTrue(memo.exists())

    def test_creates_records_dir_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "output"

            _cleanup_old_outputs(out, logging.getLogger("test"))

            self.assertTrue((out / "records").is_dir())


class ParserTests(unittest.TestCase):
    EXPECTED_OPTIONS = {
        "--input",
        "--selection",
        "--page-overrides",
        "--cache-dir",
        "--output-dir",
        "--ocr-cache-dir",
        "--location-cache-dir",
        "--ocr-dpi",
        "--no-header",
        "--header-font",
        "--header-band",
        "--header-size",
        "--print-margin",
        "--delay",
        "--force",
        "--all",
    }

    def test_option_set_matches_documentation(self):
        parser = _build_parser()
        options = {
            opt
            for action in parser._actions
            for opt in action.option_strings
            if opt.startswith("--") and opt != "--help"
        }
        self.assertEqual(options, self.EXPECTED_OPTIONS)

    def test_defaults(self):
        args = _build_parser().parse_args([])
        self.assertEqual(args.input, Path("input.csv"))
        self.assertEqual(args.selection, Path("selection.json"))
        self.assertEqual(args.page_overrides, Path("page_overrides.json"))
        self.assertEqual(args.cache_dir, Path("cache"))
        self.assertEqual(args.output_dir, Path("output"))
        self.assertEqual(args.ocr_cache_dir, Path("cache/ocr"))
        self.assertEqual(args.location_cache_dir, Path("cache/locations"))
        self.assertEqual(args.ocr_dpi, 110)
        self.assertEqual(args.delay, 1.5)
        self.assertEqual(args.header_band, 14.0)
        self.assertEqual(args.header_size, 8.0)
        self.assertEqual(args.print_margin, 22.68)
        self.assertFalse(args.all)
        self.assertFalse(args.no_header)
        self.assertFalse(args.force)
        self.assertIsNone(args.header_font)


if __name__ == "__main__":
    unittest.main()
