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
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from pypdf import PdfReader

from .ocr import load_cached_page_texts, ocr_page_texts, tesseract_command

# OCR は「問」を「間」「癌」「則」「剛」「岡」と、「1」を「]」や「l」と誤認することがある
_OCR_HEAD = re.compile(r"^([問間癌則剛岡])\s*([\d\]lI]+)")
_OCR_DIGIT = {"]": "1", "l": "1", "I": "1"}

# 「問」が更に別の字に誤認されても拾えるよう、問題冊子の見出し特有の
# 「…に関する次の記述を読んで」という言い回しも見出しとして扱う。
# 例:「則2 ソフトウェアの脆弱性への対応に関する次の記述を読んで」
_LOOSE_HEAD = re.compile(r"^([^\s\d]{1,2})\s*(\d{1,2})\s+.+読ん[でれざ]")

# 判定ロジックを変更したら上げて、旧キャッシュを無効化する
_LOCATION_CACHE_VERSION = 4
_TEXT_HEAD = re.compile(r"^問\s*(\d+)$")

# 一覧表の「問N」セルを見出しと誤認しないための検出用語
_QUESTION_LIST = re.compile(r"問\s*題\s*一\s*覧")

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
    """該当問のページ範囲と判定結果。"""

    pages: list[int]  # 0-based
    method: str  # override / text / ocr / fallback
    confidence: str  # high / medium / low / manual / none
    review: str = ""
    trimmed: int = 0  # 末尾のメモ用紙・注意書き・付録として除外したページ数
    key_pages: list[int] = field(default_factory=list)  # 追加した正解表ページ(0-based)
    shared: list[int] = field(default_factory=list)  # 同一ページに含まれる他の問番号

    @property
    def detail(self) -> str:
        if not self.pages:
            return "0ページ"
        suffix = f" (末尾{self.trimmed}頁除外)" if self.trimmed else ""
        if self.key_pages:
            pages = ",".join(str(i + 1) for i in self.key_pages)
            suffix += f" (+正解表p{pages})"
        if self.shared:
            suffix += f" (同一頁に問{','.join(str(n) for n in self.shared)}も含む)"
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


def has_text_layer(reader: PdfReader) -> bool:
    """先頭ページにフォントリソースがあるかでテキスト層の有無を簡易判定する。

    画像PDFに対して pypdf の extract_text を走らせるのは非常に遅いため、
    事前判定でスキップする。
    """
    for page in list(reader.pages)[:3]:
        res = page.get("/Resources")
        if res is None:
            continue
        try:
            res = res.get_object()
        except Exception:  # noqa: BLE001
            pass
        fonts = res.get("/Font") if hasattr(res, "get") else None
        if fonts:
            try:
                if len(fonts.get_object()) > 0:
                    return True
            except Exception:  # noqa: BLE001
                return True
    return False


def _is_question_list_page(text: str) -> bool:
    """問題一覧ページか（先頭付近に出る見出しで判定する）。

    一覧表のセルにある「問N」を見出しと誤認しないため、見出し抽出側は
    このページを飛ばす。OCRでは「問題一覧」が「則是一覧」「問題一時」の
    ように崩れることがあるため、「10問中4問選択」のような一覧表特有の
    表記や、先頭3行以内の「一＋覧/監」も一覧ページの印として扱う。
    """
    lines = [line.strip() for line in _norm(text).splitlines() if line.strip()]
    if any(_QUESTION_LIST.search(line) for line in lines[:8]):
        return True
    if any(re.search(r"\d\s*問\s*中", line) for line in lines[:8]):
        return True
    return any(re.search(r"一\s*[覧監]", line) for line in lines[:3])


def headings_from_texts(page_texts: list[str]) -> list[tuple[int, int]]:
    """ページ別テキストから (ページIndex, 問番号) を抽出する。"""
    heads: list[tuple[int, int]] = []
    for idx, text in enumerate(page_texts):
        if _is_question_list_page(text):
            continue
        for line in _norm(text).splitlines():
            if m := _TEXT_HEAD.match(line.strip()):
                heads.append((idx, int(m.group(1))))
    return sorted(set(heads))


def ocr_headings(page_text: str, top_lines: int = 5) -> list[tuple[int, str, int]]:
    """OCR テキストの先頭付近から (問番号, 問/間, 行位置) を抽出する。"""
    lines = [line for line in (_norm(x).strip() for x in page_text.splitlines()) if line]
    if _is_question_list_page(page_text):
        return []
    heads: list[tuple[int, str, int]] = []
    for pos, line in enumerate(lines[:top_lines]):
        if m := _OCR_HEAD.match(line):
            token = m.group(2)
            num = int("".join(_OCR_DIGIT.get(ch, ch) for ch in token))
            heads.append((num, m.group(1), pos))
        elif m := _LOOSE_HEAD.match(line):
            heads.append((int(m.group(2)), m.group(1), pos))
    return heads


def _clean_headings(heads: list[tuple]) -> list[tuple]:
    """見出し一覧から誤認らしいものを落とす（ページ範囲は変えない）。

    - 最初の「問1」より前のページの見出し（表紙・一覧表の誤認）は落とす
    - 同一ページ内で、先に現れた見出しより番号が小さいものは落とす
      （「問9 …設問」と改行された「問1」のような誤認。解答例のように
      1ページに複数の問が正しく並ぶ場合は番号が増えるので残る）
    """
    ordered = sorted(heads, key=lambda h: (h[0], h[3] if len(h) > 3 else 0, h[1]))
    first_one = next((h[0] for h in ordered if h[1] == 1), None)
    if first_one is not None:
        ordered = [h for h in ordered if h[0] >= first_one]
    cleaned: list[tuple] = []
    page_max: dict[int, int] = {}
    for h in ordered:
        idx, num = h[0], h[1]
        if num <= page_max.get(idx, 0):
            continue
        page_max[idx] = num
        cleaned.append(h)
    return cleaned


def _missing_between(heads: list[tuple], qnum: int, next_num: int | None) -> list[int]:
    """対象問と次の問の間で検出できなかった問番号（見出し欠落の疑い）。"""
    if next_num is None or next_num <= qnum + 1:
        return []
    detected = {h[1] for h in heads}
    return [n for n in range(qnum + 1, next_num) if n not in detected]


def _shared_questions(
    heads: list[tuple], pages: list[int], qnum: int, key_pages: list[int]
) -> list[int]:
    """採用ページに他の問の見出しも含まれるか（解答例・採点講評に多い）。"""
    key_set = set(key_pages)
    return sorted(
        {
            h[1]
            for h in heads
            if h[0] in set(pages) and h[1] != qnum and h[0] not in key_set
        }
    )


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


def pdf_page_texts(reader: PdfReader, pdf_path: Path) -> list[str]:
    """テキスト層のある PDF のページ別テキスト（取得不可なら空文字）。

    poppler の pdftotext が使える場合はこちらを使う（pypdf の Pure Python
    テキスト抽出より圧倒的に速い）。無ければ pypdf にフォールバックする。
    """
    total = len(reader.pages)
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            result = subprocess.run(
                [pdftotext, "-layout", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
            if result.returncode == 0:
                parts = result.stdout.split("\f")
                if parts and parts[-1].strip() == "":
                    parts = parts[:-1]
                if len(parts) == total:
                    return [_norm(t) for t in parts]
        except Exception:  # noqa: BLE001 - フォールバックへ
            pass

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


# 冊子の末尾に付く付録（言語の解説など）の開始ページを示す語句。
# 空白を除いたテキストで探すため、OCRの空白ゆれに強い。
_APPENDIX_MARKERS = (
    "プログラムで使用するAPIの説明",
    "アセンブラ言語の仕様",
    "表計算ソフトの機能",
    "言語の記述形式",
    "演算子と優先順位",
    "用例・解説",
)


def _is_appendix_start(text: str) -> bool:
    """付録の開始ページか（ページ冒頭付近の題で判定する）。"""
    head = re.sub(r"\s+", "", _norm(text))[:700]
    return any(marker in head for marker in _APPENDIX_MARKERS)


def trim_trailing_pages(
    pages: list[int], texts: list[str], logger: logging.Logger, label: str
) -> tuple[list[int], int]:
    """選択範囲の末尾から非問題ページを除く（最低1ページは残す）。

    末尾のメモ用紙・注意書きに加え、最終問の後ろに綴じられた付録
    （Perl等の言語解説、FEのAPI・CASLI・表計算の仕様など）も除く。
    付録はメモ用紙より前に来るため、末尾から順に見るだけでは途中で
    止まってしまい、付録全体が残ってしまうことがあった。
    """
    kept = list(pages)
    removed = 0
    while len(kept) > 1 and 0 <= kept[-1] < len(texts) and _is_trailing_page(texts[kept[-1]]):
        kept.pop()
        removed += 1
    # 付録開始ページ以降が「設問」を含まないなら、そこから先は範囲外。
    # 本文中の「付録は末尾を参照」のような参照箇所は、後ろに設問が
    # 続くため誤って切られない。
    for pos in range(1, len(kept)):
        idx = kept[pos]
        if not (0 <= idx < len(texts)) or not _is_appendix_start(texts[idx]):
            continue
        rest = kept[pos:]
        if all(
            0 <= i < len(texts) and "設問" not in texts[i] and "設間" not in texts[i]
            for i in rest
        ):
            removed += len(rest)
            kept = kept[:pos]
        break
    if removed:
        logger.info("%s: 末尾のメモ用紙・注意書き・付録 %d ページを除外", label, removed)
    return kept, removed


def _is_answer_key_page(text: str) -> bool:
    """「問番号／正解」の表が載っているページか。"""
    return "正解" in text and ("問番号" in text or text.count("問") >= 3)


def prepend_answer_key(
    pages: list[int], page_texts: list[str], qnum: int, logger: logging.Logger
) -> tuple[list[int], list[int]]:
    """FE/SG の解答例は冒頭に全問の正解表、その後に出題趣旨がある。

    出題趣旨だけでは正解が分からないため、正解表が複数ページに続く場合も
    先頭から連続する正解表ページをすべて追加する。
    """
    if not pages or not page_texts:
        return pages, []
    key_pages: list[int] = []
    for idx, text in enumerate(page_texts):
        if not _is_answer_key_page(text):
            break
        key_pages.append(idx)
    if not key_pages:
        return pages, []
    added = [i for i in key_pages if i not in pages]
    logger.info(
        "問%d: 解答例の正解表ページ %s を追加",
        qnum,
        ",".join(str(i + 1) for i in key_pages),
    )
    return added + pages, key_pages


def _locate_question_uncached(
    pdf_path: Path,
    qnum: int,
    override: str | None,
    logger: logging.Logger,
    ocr_cache_dir: Path,
    ocr_dpi: int = 110,
    trim_trailing: bool = False,
    answer_key: bool = False,
    jobs: int = 1,
) -> Location:
    """キャッシュを使わずに該当問のページ範囲を判定する。"""
    reader = PdfReader(str(pdf_path))
    total = len(reader.pages)

    if override:
        return Location(parse_page_range(override, total), "override", "manual", "手動指定")

    # テキスト抽出は1PDFにつき1回だけ。画像PDFでは完全にスキップする。
    page_texts = pdf_page_texts(reader, pdf_path) if has_text_layer(reader) else []
    heads = _clean_headings(headings_from_texts(page_texts))
    if heads:
        pages = range_from_headings(heads, qnum, total)
        if pages:
            trimmed = 0
            if trim_trailing:
                pages, trimmed = trim_trailing_pages(pages, page_texts, logger, f"問{qnum}")
            key_pages: list[int] = []
            if answer_key:
                pages, key_pages = prepend_answer_key(pages, page_texts, qnum, logger)
            start = pages[0] if not key_pages else next(
                (i for i, n in heads if n == qnum), pages[0]
            )
            next_num = next(
                (n for i, n in heads if i > start and n != qnum), None
            )
            missing = _missing_between(heads, qnum, next_num)
            review = ""
            confidence = "high"
            if missing:
                confidence = "medium"
                review = (
                    f"次の問{next_num}までに問{','.join(str(n) for n in missing)}"
                    "の見出しが検出できず / 境界を要確認"
                )
            return Location(
                pages, "text", confidence, review,
                trimmed=trimmed, key_pages=key_pages,
                shared=_shared_questions(heads, pages, qnum, key_pages),
            )
        logger.info("テキスト層に問%d が無いため OCR に切り替え", qnum)

    # 既存のOCRキャッシュだけで境界が決まる場合は、tesseract無しでも
    # 再判定する（キャッシュが温まっている再実行を守るため）。
    texts: list[str] | None = None
    cached = load_cached_page_texts(pdf_path, ocr_cache_dir, ocr_dpi, total)
    if cached is not None:
        cached_texts, covered = cached
        cached_heads = _clean_headings(
            [
                (idx, num)
                for idx, text in enumerate(cached_texts)
                for num, _char, _pos in ocr_headings(text)
            ]
        )
        cached_starts = [idx for idx, num in cached_heads if num == qnum]
        if cached_starts:
            cached_start = cached_starts[0]
            has_next = any(
                idx > cached_start and num != qnum
                for idx, num in cached_heads
            )
            if has_next or covered >= total:
                texts = cached_texts
                logger.info("問%d: OCRキャッシュから範囲を判定", qnum)

    if texts is None:
        if tesseract_command() is None:
            return Location(
                list(range(total)),
                "fallback",
                "none",
                "tesseract が利用できず OCR 不可 (冊子全体を採用)",
            )

        seen: list[tuple[int, int]] = []

        def _stop_after(idx: int, text: str) -> bool:
            # 対象問と次の問の見出しを見つけたら、範囲が確定するので残りのOCRを省略する
            for num, _char, _pos in ocr_headings(text):
                seen.append((idx, num))
            starts = [i for i, n in seen if n == qnum]
            if not starts:
                return False
            return any(i > starts[0] and n != qnum for i, n in seen)

        try:
            texts = ocr_page_texts(
                pdf_path, ocr_cache_dir, ocr_dpi, logger,
                workers=jobs, stop_after=_stop_after,
            )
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
    ocr_heads = _clean_headings(ocr_heads)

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
    next_head = next(
        (h for h in ocr_heads if h[0] > start and h[1] != qnum), None
    )
    next_idx = next_head[0] if next_head else None
    next_num = next_head[1] if next_head else None
    end = total - 1 if next_idx is None else max(start, next_idx - 1)
    pages = list(range(start, end + 1))
    trimmed = 0
    if trim_trailing:
        pages, trimmed = trim_trailing_pages(pages, texts, logger, f"問{qnum}")
    key_pages: list[int] = []
    if answer_key:
        pages, key_pages = prepend_answer_key(pages, texts, qnum, logger)
    shared = _shared_questions(ocr_heads, pages, qnum, key_pages)

    missing = _missing_between(ocr_heads, qnum, next_num)
    if missing:
        return Location(
            pages, "ocr", "low",
            f"次の問{next_num}までに問{','.join(str(n) for n in missing)}"
            "の見出しが検出できず / 境界を要確認",
            trimmed=trimmed, key_pages=key_pages, shared=shared,
        )
    detected = {num for _, num, _, _ in ocr_heads}
    if char == "問" and pos < 3 and len(detected) >= 2:
        return Location(
            pages, "ocr", "high", trimmed=trimmed,
            key_pages=key_pages, shared=shared,
        )
    if char == "問" and pos < 3:
        return Location(
            pages, "ocr", "medium", "OCR見出しが1件のみ / 境界を要確認",
            trimmed=trimmed, key_pages=key_pages, shared=shared,
        )
    return Location(
        pages, "ocr", "low", "OCR見出しの文字・位置が不確実 / 要確認",
        trimmed=trimmed, key_pages=key_pages, shared=shared,
    )


def locate_question(
    pdf_path: Path,
    qnum: int,
    override: str | None,
    logger: logging.Logger,
    ocr_cache_dir: Path,
    ocr_dpi: int = 110,
    trim_trailing: bool = False,
    answer_key: bool = False,
    location_cache_dir: Path | None = None,
    jobs: int = 1,
) -> Location:
    """該当問のページ範囲と判定方法を返す（判定結果もキャッシュ）。"""
    cache_file: Path | None = None
    if location_cache_dir is not None and override is None:
        digest = sha256(pdf_path.read_bytes()).hexdigest()[:16]
        name = (
            f"{digest}_q{qnum}_t{int(trim_trailing)}_k{int(answer_key)}"
            f"_d{ocr_dpi}_v{_LOCATION_CACHE_VERSION}.json"
        )
        location_cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = location_cache_dir / name
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                logger.info("判定キャッシュ利用: %s", cache_file.name)
                return Location(
                    pages=data["pages"],
                    method=data["method"],
                    confidence=data["confidence"],
                    review=data.get("review", ""),
                    trimmed=data.get("trimmed", 0),
                    key_pages=data.get("key_pages", []),
                    shared=data.get("shared", []),
                )
            except Exception as exc:  # noqa: BLE001 - 破損時は再計算
                logger.warning("判定キャッシュ破損、再計算します: %s", exc)

    result = _locate_question_uncached(
        pdf_path, qnum, override, logger, ocr_cache_dir,
        ocr_dpi, trim_trailing, answer_key, jobs=jobs,
    )
    if cache_file is not None:
        cache_file.write_text(
            json.dumps(
                {
                    "pages": result.pages,
                    "method": result.method,
                    "confidence": result.confidence,
                    "review": result.review,
                    "trimmed": result.trimmed,
                    "key_pages": result.key_pages,
                    "shared": result.shared,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return result
