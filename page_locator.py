#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""後方互換用のファサード。

ページ範囲判定は `locator.py`、OCR処理は `ocr.py` に分離しました。
既存の `from page_locator import ...` を壊さないため、ここで再エクスポートします。
"""

from locator import (  # noqa: F401
    Location,
    _norm,
    _locate_question_uncached,
    has_text_layer,
    headings_from_texts,
    ocr_headings,
    parse_page_range,
    pdf_page_texts,
    prepend_answer_key,
    range_from_headings,
    trim_trailing_pages,
    locate_question,
)
from ocr import (  # noqa: F401
    OCR_LANGS,
    ocr_page_texts,
    tesseract_command,
)
