"""`ocr.py` のキャッシュ（DPIごとの分け方・旧形式の引き継ぎ）のテスト。

画像化と `tesseract` の呼び出しを偽物に差し替えるため、
実PDFや `tesseract` が無くても実行できます。
"""

import hashlib
import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from pypdf import PdfWriter

from ipa_bundler import ocr as ocr_module
from ipa_bundler.ocr import ocr_page_texts

LOGGER = logging.getLogger("test")


class OcrPageTextsCacheTests(unittest.TestCase):
    """OCR結果をDPIごとに分け、途中から再開できるキャッシュのテスト。"""

    def _make_pdf(self, td: str, pages: int = 2) -> Path:
        """中身は白紙ページだけの小さなPDFを一時フォルダに作る補助関数。"""
        pdf = Path(td) / "sample.pdf"
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(595, 842)
        with pdf.open("wb") as fh:
            writer.write(fh)
        return pdf

    def _digest(self, pdf: Path) -> str:
        """本体と同じハッシュ計算で、キャッシュファイル名のもとを求める補助関数。"""
        return hashlib.sha256(pdf.read_bytes()).hexdigest()[:16]

    def _fake_ocr(self, state: dict):
        """画像化と文字読み取りの偽物の組を返す補助関数（使ったDPIも覚えておきます）。"""
        def render(pdf_path, indices, dest, dpi, logger):
            state["dpi"] = dpi
            state["renders"].append(dpi)
            for i in indices:
                (Path(dest) / f"p-{i + 1:04d}.png").write_bytes(b"png")

        def read(img, logger):
            return f"text@{state['dpi']}-{Path(img).name}"

        return render, read

    def test_dpi_separates_cache(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = self._make_pdf(td)
            cache_dir = Path(td) / "ocr"
            state = {"dpi": None, "renders": []}
            render, read = self._fake_ocr(state)

            with mock.patch.object(ocr_module, "_render_pages", render), \
                    mock.patch.object(ocr_module, "_read_ocr_text", read):
                at110 = ocr_page_texts(pdf, cache_dir, 110, LOGGER)
                again110 = ocr_page_texts(pdf, cache_dir, 110, LOGGER)
                at200 = ocr_page_texts(pdf, cache_dir, 200, LOGGER)
                again200 = ocr_page_texts(pdf, cache_dir, 200, LOGGER)

            self.assertEqual(at110, ["text@110-p-0001.png", "text@110-p-0002.png"])
            self.assertEqual(again110, at110)
            self.assertEqual(at200, ["text@200-p-0001.png", "text@200-p-0002.png"])
            self.assertEqual(again200, at200)
            # DPIごとに1回だけレンダリングする（再実行時はキャッシュ利用）
            self.assertEqual(state["renders"], [110, 200])

            digest = self._digest(pdf)
            names = sorted(p.name for p in cache_dir.glob("*.json"))
            self.assertEqual(names, [f"{digest}_d110.json", f"{digest}_d200.json"])

    def test_legacy_cache_only_reused_for_default_dpi(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = self._make_pdf(td)
            cache_dir = Path(td) / "ocr"
            cache_dir.mkdir(parents=True)
            digest = self._digest(pdf)
            (cache_dir / f"{digest}.json").write_text(
                json.dumps({"0": "legacy0", "1": "legacy1"}),
                encoding="utf-8",
            )

            def fail_render(*args, **kwargs):
                raise AssertionError("既定DPIでは再計算しない")

            with mock.patch.object(ocr_module, "_render_pages", fail_render):
                self.assertEqual(
                    ocr_page_texts(pdf, cache_dir, 110, LOGGER),
                    ["legacy0", "legacy1"],
                )

            # DPIを変えた場合は旧キャッシュを引き継がず、再計算して新形式で保存する
            state = {"dpi": None, "renders": []}
            render, read = self._fake_ocr(state)
            with mock.patch.object(ocr_module, "_render_pages", render), \
                    mock.patch.object(ocr_module, "_read_ocr_text", read):
                fresh = ocr_page_texts(pdf, cache_dir, 200, LOGGER)

            self.assertEqual(
                fresh, ["text@200-p-0001.png", "text@200-p-0002.png"]
            )
            self.assertTrue((cache_dir / f"{digest}_d200.json").exists())


    def test_workers_run_in_parallel_and_preserve_order(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = self._make_pdf(td, pages=4)
            cache_dir = Path(td) / "ocr"
            lock = threading.Lock()
            state = {"active": 0, "max_active": 0}

            def render(pdf_path, indices, dest, dpi, logger):
                for i in indices:
                    (Path(dest) / f"p-{i + 1:04d}.png").write_bytes(b"png")

            def read(img, logger):
                name = Path(img).name
                with lock:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                try:
                    # 後ろのページほど早く終わらせる（完了順をずらす）
                    page = int(name[2:6])
                    time.sleep(0.02 * (5 - page))
                    return f"text-{name}"
                finally:
                    with lock:
                        state["active"] -= 1

            with mock.patch.object(ocr_module, "_render_pages", render), \
                    mock.patch.object(ocr_module, "_read_ocr_text", read):
                texts = ocr_page_texts(pdf, cache_dir, 110, LOGGER, workers=4)

            self.assertEqual(
                texts, [f"text-p-{i:04d}.png" for i in range(1, 5)]
            )
            self.assertGreaterEqual(state["max_active"], 2)


    def test_stop_after_skips_remaining_pages_and_resumes_later(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = self._make_pdf(td, pages=10)
            cache_dir = Path(td) / "ocr"
            rendered: list[int] = []

            def render(pdf_path, indices, dest, dpi, logger):
                rendered.extend(indices)
                for i in indices:
                    (Path(dest) / f"p-{i + 1:04d}.png").write_bytes(b"png")

            def read(img, logger):
                return f"text-{Path(img).name}"

            with mock.patch.object(ocr_module, "_render_pages", render), \
                    mock.patch.object(ocr_module, "_read_ocr_text", read):
                # workers=1 のバッチは4ページ。3ページ目で停止条件を満たす。
                texts = ocr_page_texts(
                    pdf, cache_dir, 110, LOGGER,
                    stop_after=lambda idx, text: idx == 3,
                )

            self.assertEqual(rendered, [0, 1, 2, 3])
            self.assertEqual(texts[:4], [f"text-p-{i:04d}.png" for i in range(1, 5)])
            self.assertEqual(texts[4:], [""] * 6)

            digest = self._digest(pdf)
            cached = json.loads(
                (cache_dir / f"{digest}_d110.json").read_text(encoding="utf-8")
            )
            self.assertEqual(sorted(cached.keys(), key=int), ["0", "1", "2", "3"])

            # 続きは前回の途中結果から再開する
            rendered.clear()
            with mock.patch.object(ocr_module, "_render_pages", render), \
                    mock.patch.object(ocr_module, "_read_ocr_text", read):
                full = ocr_page_texts(pdf, cache_dir, 110, LOGGER)
            self.assertEqual(rendered, [4, 5, 6, 7, 8, 9])
            self.assertTrue(all(full))


if __name__ == "__main__":
    unittest.main()
