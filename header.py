#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""結合PDFの全ページ上部に、CSVレコード確認用ヘッダを挿入する。

元ページの内容は少しだけ縮小して下方へずらし、上部に空白帯を作ってから
ヘッダを描画するため、図表や文字と重ならない。
"""

from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, Transformation
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# 日本語 TTF の候補（CFF/OTC は reportlab の TTFont で扱えないため、TTF を優先）
FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/ipafont/ipag.ttf",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
)

_FONT_NAME = "BundlerJapanese"
_CID_FONT = "HeiseiKakuGo-W5"
_registered = False


@dataclass
class HeaderSpec:
    row: int
    kubun: str
    period: str
    question: str
    title: str

    def text(self) -> str:
        return f"#{self.row} | {self.kubun} | {self.period} | {self.question} | {self.title}"


def find_font(explicit: Path | None, logger: logging.Logger) -> str:
    """利用できる日本語フォントの reportlab 登録名を返す。"""
    global _registered
    if _registered:
        return _FONT_NAME

    candidates: list[Path] = []
    if explicit:
        candidates.append(explicit)
    if env := os.environ.get("BUNDLER_HEADER_FONT"):
        candidates.append(Path(env))
    candidates.extend(Path(p) for p in FONT_CANDIDATES)

    for path in candidates:
        if not path.is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont(_FONT_NAME, str(path)))
            logger.info("ヘッダフォント: %s", path)
            _registered = True
            return _FONT_NAME
        except Exception as exc:  # noqa: BLE001 - 次の候補へ
            logger.warning("フォント利用不可 (%s): %s", path, exc)

    try:
        pdfmetrics.registerFont(UnicodeCIDFont(_CID_FONT))
        logger.warning("日本語TTFが見つからないため CIDフォント %s を使用", _CID_FONT)
        _registered = True
        return _CID_FONT
    except Exception:  # noqa: BLE001
        logger.error("日本語フォントが利用できません。ヘッダ挿入をスキップします")
        return ""


def _fit(text: str, font: str, size: float, max_width: float) -> str:
    """幅に収まるよう末尾を '…' で省略する。"""
    if pdfmetrics.stringWidth(text, font, size) <= max_width:
        return text
    ellipsis = "…"
    limit = max_width - pdfmetrics.stringWidth(ellipsis, font, size)
    out = ""
    for ch in text:
        if pdfmetrics.stringWidth(out + ch, font, size) > limit:
            break
        out += ch
    return out + ellipsis


def _overlay(spec: HeaderSpec, width: float, height: float, band: float,
             font: str, size: float) -> PdfReader:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height), pageCompression=1)
    c.setFillColor(HexColor("#F2F4F7"))
    c.rect(0, height - band, width, band, fill=1, stroke=0)
    c.setStrokeColor(HexColor("#B8BEC8"))
    c.setLineWidth(0.5)
    c.line(0, height - band, width, height - band)
    c.setFillColor(HexColor("#1A1D21"))
    c.setFont(font, size)
    text = _fit(spec.text(), font, size, width - 12)
    c.drawString(6, height - band + (band - size) / 2 + 1, text)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf)


def add_headers(
    bundle,  # pypdf.PdfWriter
    spans: list[tuple[int, int, HeaderSpec]],
    logger: logging.Logger,
    font: str,
    band: float = 22.0,
    size: float = 8.0,
) -> int:
    """spans のページ範囲に対応するヘッダを描画し、処理ページ数を返す。"""
    if not font:
        return 0
    lookup: dict[int, HeaderSpec] = {}
    for start, end, spec in spans:
        for idx in range(start, end + 1):
            lookup[idx] = spec

    count = 0
    for idx, page in enumerate(bundle.pages):
        spec = lookup.get(idx)
        if spec is None:
            continue
        width = float(page.mediabox.width)
        height = float(page.mediabox.height)

        # /Rotate を正規化してから縮小・下方移動する（回転ページも上部にヘッダを置く）
        rot = int(page.rotation) % 360
        if rot == 180:
            page.add_transformation(Transformation().rotate(180).translate(width, height))
            page.rotation = 0
        elif rot in (90, 270):
            # 横長ページは座標変換が複雑なため、内容を壊さずヘッダのみ見送る
            logger.warning("ページ%d: 回転 %d° はヘッダ未対応のためスキップ", idx + 1, rot)
            continue

        scale = (height - band) / height
        dx = (width - scale * width) / 2
        page.add_transformation(Transformation().scale(scale).translate(dx, 0))
        page.merge_page(_overlay(spec, width, height, band, font, size).pages[0])
        count += 1
    return count
