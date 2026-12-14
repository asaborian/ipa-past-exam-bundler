#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画像PDFをレンダリングし、ローカルOCRでページ別テキストを得る。"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from pypdf import PdfReader

OCR_LANGS = "jpn"

# DPIを含まない旧キャッシュ形式を引き継ぐ際の既定DPI
_LEGACY_CACHE_DPI = 110


def tesseract_command() -> str | None:
    """実行する tesseract のパス（環境変数で上書き可能）。"""
    return os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")


def _render_pages(
    pdf_path: Path, indices: list[int], dest: Path, dpi: int, logger: logging.Logger
) -> None:
    """指定ページだけを PNG にレンダリングする（pypdfium2 → pdftoppm の順に試行）。"""
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        for i in indices:
            doc[i].render(scale=dpi / 72).to_pil().save(dest / f"p-{i + 1:04d}.png")
        return
    except ImportError:
        logger.info("pypdfium2 が無いため pdftoppm を使用します")
    except Exception as exc:  # noqa: BLE001
        logger.warning("pypdfium2 での描画に失敗 (%s)、pdftoppm を試します", exc)

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise RuntimeError("ページ描画ツールがありません (pypdfium2 または pdftoppm)")
    for i in indices:
        prefix = dest / f"p-{i + 1:04d}"
        subprocess.run(
            [
                pdftoppm,
                "-f",
                str(i + 1),
                "-l",
                str(i + 1),
                "-r",
                str(dpi),
                "-png",
                "-singlefile",
                str(pdf_path),
                str(prefix),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )


def _read_ocr_text(img: Path, logger: logging.Logger) -> str:
    cmd = tesseract_command()
    if not cmd:
        raise RuntimeError("tesseract が見つかりません (TESSERACT_CMD を指定可能)")
    result = subprocess.run(
        [cmd, str(img), "stdout", "-l", OCR_LANGS, "--psm", "6"],
        capture_output=True,
        text=True,
        timeout=300,
        env=os.environ.copy(),
    )
    if result.returncode != 0:
        raise RuntimeError(f"tesseract 失敗: {result.stderr.strip()[:200]}")
    return result.stdout


def _ocr_rendered_pages(
    images: list[Path], logger: logging.Logger, workers: int
) -> list[str]:
    """レンダリング済みページ画像をOCRする（workers>1でページ並列、順序は維持）。"""
    if workers > 1 and len(images) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(
                executor.map(lambda img: _read_ocr_text(img, logger), images)
            )
    return [_read_ocr_text(img, logger) for img in images]


def load_cached_page_texts(
    pdf_path: Path, cache_dir: Path, dpi: int, total: int
) -> tuple[list[str], int] | None:
    """既存のOCRキャッシュだけを読み、(ページ別テキスト, キャッシュ済み頁数) を返す。

    キャッシュが無い・読めない場合は None。キャッシュ済みの範囲だけで
    境界が判定できる場合は、tesseract が無くても再判定できる。
    """
    digest = sha256(pdf_path.read_bytes()).hexdigest()[:16]
    candidates = [cache_dir / f"{digest}_d{dpi}.json"]
    if dpi == _LEGACY_CACHE_DPI:
        candidates.append(cache_dir / f"{digest}.json")
    for source_file in candidates:
        if not source_file.exists():
            continue
        try:
            data = json.loads(source_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 読めなければ無いのと同じ
            return None
        texts = [str(data.get(str(i), "")) for i in range(total)]
        covered = sum(1 for i in range(total) if str(i) in data)
        return texts, covered
    return None


def ocr_page_texts(
    pdf_path: Path,
    cache_dir: Path,
    dpi: int,
    logger: logging.Logger,
    workers: int = 1,
    stop_after: Callable[[int, str], bool] | None = None,
) -> list[str]:
    """ページごとの OCR テキストを返す（PDF 内容ハッシュと DPI でキャッシュ）。

    stop_after を渡すと、OCRしたページに対して順に評価し True が返った時点で
    早期終了する（残りのページは空文字。途中結果はキャッシュされ、次回再開する）。
    """
    digest = sha256(pdf_path.read_bytes()).hexdigest()[:16]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{digest}_d{dpi}.json"
    source_file = cache_file
    if not source_file.exists() and dpi == _LEGACY_CACHE_DPI:
        # 旧形式（DPIなし）のキャッシュは既定DPIで作成されたものとして引き継ぐ
        source_file = cache_dir / f"{digest}.json"
    data: dict[str, str] = {}
    if source_file.exists():
        try:
            data = json.loads(source_file.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("OCRキャッシュ破損、再生成します: %s", exc)
            data = {}

    total = len(PdfReader(str(pdf_path)).pages)
    missing = [i for i in range(total) if str(i) not in data]
    if missing:
        logger.info("OCR: %d ページを処理 (dpi=%d)", len(missing), dpi)
    processed = False
    pending = missing
    batch_size = max(4, workers * 2)
    while pending:
        batch = pending[:batch_size]
        pending = pending[len(batch) :]
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            _render_pages(pdf_path, batch, temp, dpi, logger)
            images = [temp / f"p-{i + 1:04d}.png" for i in batch]
            for i, text in zip(batch, _ocr_rendered_pages(images, logger, workers)):
                data[str(i)] = text
        processed = True
        # 途中結果を保存し、早期終了しても次回続きから再開できるようにする
        cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if stop_after is not None and any(
            stop_after(i, data[str(i)]) for i in batch
        ):
            break
    if processed:
        logger.info("OCRキャッシュ保存: %s", cache_file.name)
    else:
        logger.info("OCRキャッシュ利用: %s", source_file.name)
    return [data.get(str(i), "") for i in range(total)]
