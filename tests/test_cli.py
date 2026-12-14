"""`cli.py` の CSV/JSON 読み込み・問の解釈・オプション定義などのテスト。

ネットワークや実PDFは使わず、設定ファイルの読み方や
コマンドライン引数の既定値が意図どおりかを確認します。

用語: 「モック」は本物の代わりに使う偽物の部品のことです（GLOSSARY.md 参照）。
"""

import argparse
import csv
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ipa_bundler.cli import (
    _build_parser,
    _check_fingerprints,
    _cleanup_old_outputs,
    _parse_question,
    _positive_int,
    _record_fingerprint,
    _resolve_jobs,
    _warn_if_no_target,
    load_page_overrides,
    load_page_overrides_fingerprints,
    load_rows,
    load_selection,
    load_selection_fingerprints,
    main,
)
from ipa_bundler.errors import SkipRecord


class ParseQuestionTests(unittest.TestCase):
    """「午後Ⅰ 問3」のような `問` 列の表記を正しく読み取れるかのテスト。"""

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
    """`selection.json` から処理対象の行番号を読み込むテスト。"""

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
    """`page_overrides.json`（ページ範囲の手動修正）の読み込み方のテスト。"""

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
    """`input.csv` の読み込み（BOM付きでも読めること）のテスト。"""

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
    """実行開始時に前回の生成PDFだけを片付け、他のファイルは残すことのテスト。"""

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
    """コマンドラインのオプション名と既定値がドキュメントと一致しているかのテスト。

    オプションを足したり名前を変えたりしたら、ここも一緒に直してください。
    """

    EXPECTED_OPTIONS = {
        "--input",
        "--selection",
        "--page-overrides",
        "--cache-dir",
        "--output-dir",
        "--ocr-cache-dir",
        "--location-cache-dir",
        "--ocr-dpi",
        "--jobs",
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
        self.assertIsNone(args.jobs)
        self.assertEqual(args.delay, 1.5)
        self.assertEqual(args.header_band, 14.0)
        self.assertEqual(args.header_size, 8.0)
        self.assertEqual(args.print_margin, 22.68)
        self.assertFalse(args.all)
        self.assertFalse(args.no_header)
        self.assertFalse(args.force)
        self.assertIsNone(args.header_font)


class FingerprintTests(unittest.TestCase):
    """行ずれ検知用の「指紋」（行の目印）の読み込みと警告のテスト。"""

    RECORD = {"試験区分": " SC ", "出題年度期": "令和6年春", "問": "午後 問1"}

    def test_fingerprint_format_strips_whitespace(self):
        self.assertEqual(
            _record_fingerprint(self.RECORD), "SC|令和6年春|午後 問1"
        )

    def test_load_selection_fingerprints(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "selection.json"
            path.write_text(
                json.dumps(
                    {"rows": [31], "fingerprints": {"31": "SC|令和6年春|午後 問1"}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                load_selection_fingerprints(path), {31: "SC|令和6年春|午後 問1"}
            )
            # fingerprints が無ければ空
            path.write_text('{"rows": [1]}', encoding="utf-8")
            self.assertEqual(load_selection_fingerprints(path), {})
        self.assertEqual(load_selection_fingerprints(None), {})
        self.assertEqual(load_selection_fingerprints(Path("absent.json")), {})

    def test_load_page_overrides_fingerprints(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "page_overrides.json"
            path.write_text(
                json.dumps(
                    {"_fingerprints": {"31": "SC|令和6年春|午後 問1"}, "31": "3-12"},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                load_page_overrides_fingerprints(path),
                {31: "SC|令和6年春|午後 問1"},
            )
        self.assertEqual(load_page_overrides_fingerprints(None), {})

    def test_check_matching_fingerprint_is_silent(self):
        logger = mock.Mock()
        rows = [self.RECORD]
        _check_fingerprints(rows, {1: "SC|令和6年春|午後 問1"}, "selection.json", logger)
        logger.warning.assert_not_called()

    def test_check_mismatch_and_out_of_range_warn(self):
        logger = mock.Mock()
        rows = [self.RECORD]
        _check_fingerprints(
            rows,
            {1: "XX|令和6年春|午後 問1", 9: "SC|令和6年春|午後 問1"},
            "selection.json",
            logger,
        )
        self.assertEqual(logger.warning.call_count, 2)
        messages = " ".join(str(c) for c in logger.warning.call_args_list)
        self.assertIn("指紋不一致", messages)
        self.assertIn("範囲外", messages)
        # 1件目の引数は (書式, label, 行番号, 指定値, 現在値)
        self.assertEqual(logger.warning.call_args_list[0].args[2], 1)
        self.assertEqual(logger.warning.call_args_list[1].args[2], 9)

    def test_warn_if_no_target_warns_when_empty(self):
        logger = mock.Mock()
        _warn_if_no_target(set(), False, logger)
        logger.warning.assert_called_once()
        message = " ".join(str(c) for c in logger.warning.call_args_list)
        self.assertIn("rows", message)
        self.assertIn("--all", message)

    def test_warn_if_no_target_silent_when_selected_or_all(self):
        logger = mock.Mock()
        _warn_if_no_target({1}, False, logger)
        _warn_if_no_target(set(), True, logger)
        logger.warning.assert_not_called()


class MainFingerprintTests(unittest.TestCase):
    """指紋が一致しなくても、警告を出して処理自体は続けることのテスト（全体）。"""

    def test_mismatch_warns_in_log_and_processing_continues(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "input.csv").write_text(
                "試験区分,出題年度期,問,タイトル\nSV,平成19年春,午後Ⅰ 問1,旧問題\n",
                encoding="utf-8-sig",
            )
            (td_path / "selection.json").write_text(
                json.dumps(
                    {"rows": [1], "fingerprints": {"1": "XX|令和6年春|午後 問1"}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            rc = main([
                "--input", str(td_path / "input.csv"),
                "--selection", str(td_path / "selection.json"),
                "--page-overrides", str(td_path / "absent.json"),
                "--output-dir", str(td_path / "out"),
                "--cache-dir", str(td_path / "cache"),
            ])

            self.assertEqual(rc, 0)  # 対象外スキップのみでエラーなし
            log = (td_path / "out" / "run.log").read_text(encoding="utf-8")
            self.assertIn("指紋不一致", log)
            with (td_path / "out" / "report.csv").open(
                encoding="utf-8-sig", newline=""
            ) as fh:
                report = list(csv.DictReader(fh))
            self.assertEqual(report[0]["status"], "skip")

    def test_empty_rows_warns_how_to_select_targets(self):
        """rows が空のまま実行したら、選び方（rows記入か --all）を警告する。"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "input.csv").write_text(
                "試験区分,出題年度期,問,タイトル\nSV,平成19年春,午後Ⅰ 問1,旧問題\n",
                encoding="utf-8-sig",
            )
            (td_path / "selection.json").write_text(
                '{"rows": []}', encoding="utf-8"
            )

            rc = main([
                "--input", str(td_path / "input.csv"),
                "--selection", str(td_path / "selection.json"),
                "--page-overrides", str(td_path / "absent.json"),
                "--output-dir", str(td_path / "out"),
                "--cache-dir", str(td_path / "cache"),
            ])

            self.assertEqual(rc, 0)
            log = (td_path / "out" / "run.log").read_text(encoding="utf-8")
            self.assertIn("対象行が0件です", log)
            self.assertIn("--all", log)


class JobsTests(unittest.TestCase):
    """OCRの並列数（同時に処理するページ数）の決め方のテスト。"""

    def test_resolve_jobs_explicit_value(self):
        self.assertEqual(_resolve_jobs(3), 3)
        self.assertEqual(_resolve_jobs(1), 1)

    def test_resolve_jobs_auto_is_cpu_count_capped_at_4(self):
        self.assertEqual(_resolve_jobs(None), min(4, os.cpu_count() or 1))

    def test_positive_int(self):
        self.assertEqual(_positive_int("2"), 2)
        with self.assertRaises(argparse.ArgumentTypeError):
            _positive_int("0")


if __name__ == "__main__":
    unittest.main()
