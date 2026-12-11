#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PDF から該当「問N」のページ範囲を特定する。

優先順位:
    1. page_overrides.json による手動指定 (override)
    2. PDF のテキスト層から見出しを検出 (text)
    3. 画像化 + ローカル OCR (tesseract) で見出しを検出 (ocr)
    4. いずれも失敗した場合は冊子全体を採用し、要確認として記録 (fallback)
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from pypdf import PdfReader

OCR_LANGS = "jpn"
# OCR は「問」を「間」や「癌」と、「1」を「]」や「l」と誤認することがある
_OCR_HEAD = re.compile(r"^([問間癌])\s*([\d\]lI])")
_OCR_DIGIT = {"]": "1", "l": "1", "I": "1"}
_TEXT_HEAD = re.compile(r"^問\s*(\d+)$")

# 問題冊子の末尾に付く「メモ用紙」「試験の注意書き」の検出用語
_TRAIL_MARKERS = (
    re.compile(r"メ\s*モ\s*用\s*紙"),
    re.compile(r"答\s*案\s*用\s*紙"),
    re.compile(r"退\s*室"),
    re.compile(r"監\s*督"),
    re.compile(r"試\s*験\s*時\s*間"),
    re.compile(r"質\s*問\s*に\s*は\s*お\s*答\s*え"),
    re.compile(r"机\s*上"),
    re.compile(r"切\s*り\s*離\s*し"),
)


@dataclass
class Location:
    pages: list[int]  # 0-based
    method: str  # override / text / ocr / fallback
    confidence: str  # high / medium / low / manual / none
    review: str = ""
    trimmed: int = 0  # 末尾のメモ用紙・注意書きとして除外したページ数
    key_page: bool = False  # 正解表ページ(1ページ目)を先頭に追加したか

    @property
    def detail(self) -> str:
        if not self.pages:
            return "0ページ"
        suffix = f" (末尾{self.trimmed}頁除外)" if self.trimmed else ""
        suffix += " (+正解表p1)" if self.key_page else ""
        return f"{self.pages[0] + 1}-{self.pages[-1] + 1}{suffix}"


def _norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "")


def parse_page_range(spec: str | None, total: int) -> list[int]:
    """'3-6,9' のような指定を 0-based ページ列へ。None/空なら全ページ。"""
    if not spec:
        return list(range(total))
    result: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = max(1, int(a)), min(total, int(b))
            result.extend(range(lo - 1, hi))
        else:
            p = int(part)
            if 1 <= p <= total:
                result.append(p - 1)
    return sorted(set(result)) or list(range(total))


def text_headings(reader: PdfReader) -> list[tuple[int, int]]:
    """テキスト層から (ページIndex, 問番号) を抽出する。"""
    heads: list[tuple[int, int]] = []
    for idx, page in enumerate(reader.pages):
        try:
            text = _norm(page.extract_text())
        except Exception:  # noqa: BLE001
            continue
        for line in text.splitlines():
            if m := _TEXT_HEAD.match(line.strip()):
                heads.append((idx, int(m.group(1))))
    return sorted(set(heads))


def ocr_headings(page_text: str, top_lines: int = 5) -> list[tuple[int, str, int]]:
    """OCR テキストの先頭付近から (問番号, 問/間, 行位置) を抽出する。"""
    lines = [line for line in (_norm(x).strip() for x in page_text.splitlines()) if line]
    heads: list[tuple[int, str, int]] = []
    for pos, line in enumerate(lines[:top_lines]):
        if m := _OCR_HEAD.match(line):
            token = m.group(2)
            num = int(_OCR_DIGIT.get(token, token))
            heads.append((num, m.group(1), pos))
    return heads


def range_from_headings(
    headings: list[tuple[int, int]], qnum: int, total: int
) -> list[int] | None:
    """対象問の開始ページから次の問の直前（なければ末尾）までのページ列。"""
    starts = [idx for idx, num in headings if num == qnum]
    if not starts:
        return None
    start = starts[0]
    next_idx = next((idx for idx, num in headings if idx > start and num != qnum), None)
    end = total - 1 if next_idx is None else max(start, next_idx - 1)
    return list(range(start, end + 1))


def pdf_page_texts(reader: PdfReader) -> list[str]:
    """テキスト層のある PDF のページ別テキスト（取得不可なら空文字）。"""
    out: list[str] = []
    for page in reader.pages:
        try:
            out.append(_norm(page.extract_text()))
        except Exception:  # noqa: BLE001
            out.append("")
    return out


def _is_trailing_page(text: str) -> bool:
    """メモ用紙・試験注意書きページか（単語の間に入る空白を許容）。"""
    if re.search(r"メ\s*モ\s*用\s*紙", text):
        return True
    return sum(1 for marker in _TRAIL_MARKERS if marker.search(text)) >= 2


def trim_trailing_pages(
    pages: list[int], texts: list[str], logger: logging.Logger, label: str
) -> tuple[list[int], int]:
    """ selected range の末尾から非問題ページを除く（最低1ページは残す）。"""
    kept = list(pages)
    removed = 0
    while len(kept) > 1 and 0 <= kept[-1] < len(texts) and _is_trailing_page(texts[kept[-1]]):
        kept.pop()
        removed += 1
    if removed:
        logger.info("%s: 末尾のメモ用紙・注意書き %d ページを除外", label, removed)
    return kept, removed


def prepend_answer_key(
    pages: list[int], first_text: str, qnum: int, logger: logging.Logger
) -> tuple[list[int], bool]:
    """FE/SG の解答例は p1 に全問の正解表、p2以降に出題趣旨がある。

    出題趣旨だけでは正解が分からないため、正解表ページを先頭に足す。
    """
    if not pages or 0 in pages:
        return pages, False
    if "正解" in first_text and ("問番号" in first_text or first_text.count("問") >= 3):
        logger.info("問%d: 解答例p1の正解表を先頭に追加", qnum)
        return [0] + pages, True
    return pages, False


def tesseract_command() -> str | None:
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


def ocr_page_texts(
    pdf_path: Path,
    cache_dir: Path,
    dpi: int,
    logger: logging.Logger,
) -> list[str]:
    """ページごとの OCR テキストを返す（PDF 内容ハッシュでキャッシュ）。"""
    digest = sha256(pdf_path.read_bytes()).hexdigest()[:16]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{digest}.json"
    data: dict[str, str] = {}
    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("OCRキャッシュ破損、再生成します: %s", exc)
            data = {}

    total = len(PdfReader(str(pdf_path)).pages)
    missing = [i for i in range(total) if str(i) not in data]
    if missing:
        logger.info("OCR: %d ページを処理 (dpi=%d)", len(missing), dpi)
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            _render_pages(pdf_path, missing, temp, dpi, logger)
            for i in missing:
                data[str(i)] = _read_ocr_text(temp / f"p-{i + 1:04d}.png", logger)
        cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        logger.info("OCRキャッシュ保存: %s", cache_file.name)
    else:
        logger.info("OCRキャッシュ利用: %s", cache_file.name)
    return [data.get(str(i), "") for i in range(total)]


def locate_question(
    pdf_path: Path,
    qnum: int,
    override: str | None,
    logger: logging.Logger,
    ocr_cache_dir: Path,
    ocr_dpi: int = 110,
    trim_trailing: bool = False,
    answer_key: bool = False,
) -> Location:
    """該当問のページ範囲と判定方法を返す。失敗しても必ず Location を返す。"""
    reader = PdfReader(str(pdf_path))
    total = len(reader.pages)

    if override:
        return Location(parse_page_range(override, total), "override", "manual", "手動指定")

    heads = text_headings(reader)
    if heads:
        pages = range_from_headings(heads, qnum, total)
        if pages:
            trimmed = 0
            page_texts = pdf_page_texts(reader) if (trim_trailing or answer_key) else []
            if trim_trailing:
                pages, trimmed = trim_trailing_pages(pages, page_texts, logger, f"問{qnum}")
            key_page = False
            if answer_key and page_texts:
                pages, key_page = prepend_answer_key(pages, page_texts[0], qnum, logger)
            return Location(pages, "text", "high", trimmed=trimmed, key_page=key_page)
        logger.info("テキスト層に問%d が無いため OCR に切り替え", qnum)

    if tesseract_command() is None:
        return Location(
            list(range(total)),
            "fallback",
            "none",
            "tesseract が利用できず OCR 不可 (冊子全体を採用)",
        )

    try:
        texts = ocr_page_texts(pdf_path, ocr_cache_dir, ocr_dpi, logger)
    except Exception as exc:  # noqa: BLE001
        return Location(
            list(range(total)),
            "fallback",
            "none",
            f"OCR 実行失敗 ({exc}) のため冊子全体を採用",
        )

    ocr_heads: list[tuple[int, int, str, int]] = []
    for page_idx, text in enumerate(texts):
        for num, char, pos in ocr_headings(text):
            ocr_heads.append((page_idx, num, char, pos))

    starts = [(i, ch, pos) for i, num, ch, pos in ocr_heads if num == qnum]
    if not starts:
        detected = sorted({num for _, num, _, _ in ocr_heads})
        return Location(
            list(range(total)),
            "fallback",
            "none",
            f"OCR で問{qnum} を検出できず (検出: {detected or 'なし'}) / 冊子全体を採用",
        )

    start, char, pos = starts[0]
    next_idx = next((i for i, num, _, _ in ocr_heads if i > start and num != qnum), None)
    end = total - 1 if next_idx is None else max(start, next_idx - 1)
    pages = list(range(start, end + 1))
    trimmed = 0
    if trim_trailing:
        pages, trimmed = trim_trailing_pages(pages, texts, logger, f"問{qnum}")
    key_page = False
    if answer_key and texts:
        pages, key_page = prepend_answer_key(pages, texts[0], qnum, logger)

    detected = {num for _, num, _, _ in ocr_heads}
    if char == "問" and pos < 3 and len(detected) >= 2:
        return Location(pages, "ocr", "high", trimmed=trimmed, key_page=key_page)
    if char == "問" and pos < 3:
        return Location(
            pages, "ocr", "medium", "OCR見出しが1件のみ / 境界を要確認",
            trimmed=trimmed, key_page=key_page,
        )
    return Location(
        pages, "ocr", "low", "OCR見出しの文字・位置が不確実 / 要確認",
        trimmed=trimmed, key_page=key_page,
    )
