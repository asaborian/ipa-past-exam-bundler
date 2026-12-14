#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""確認用ヘッダの描画（日本語フォント選択と上部帯オーバーレイ）。

描画先は `layout.py` がA4化したページ。ヘッダ文字は `#行番号 | 試験区分 |
出題年度期 | 問 | タイトル` の形式で、幅に収まらないタイトルは省略する。
"""

from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# A4 縦 (pt) — オーバーレイの描画面
A4_W, A4_H = 595.276, 841.890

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
    """ヘッダ1行分の表示内容。"""

    row: int
    kubun: str
    period: str
    question: str
    title: str

    def text(self) -> str:
        return f"#{self.row} | {self.kubun} | {self.period} | {self.question} | {self.title}"


def find_font(explicit: Path | None, logger: logging.Logger) -> str:
    """利用できる日本語フォントの reportlab 登録名を返す。空文字は不可。

    探索順は、明示指定 → 環境変数 BUNDLER_HEADER_FONT → システム候補。
    登録できないフォントは次の候補を試し、見つからなければ CID フォントへ
    切り替える（それも不可なら空文字を返し、ヘッダなしで続行する）。
    """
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
        logger.error("日本語フォントが利用できません。ヘッダ描画をスキップします")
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


def make_overlay(
    spec: HeaderSpec, band: float, margin: float, font: str, size: float
) -> PdfReader:
    """A4 面上部の固定位置にヘッダ帯を描画したオーバーレイ PDF を返す。"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(A4_W, A4_H), pageCompression=1)
    band_top = A4_H - margin
    band_bottom = band_top - band

    c.setFillColor(HexColor("#F2F4F7"))
    c.rect(margin, band_bottom, A4_W - 2 * margin, band, fill=1, stroke=0)
    c.setStrokeColor(HexColor("#B8BEC8"))
    c.setLineWidth(0.5)
    c.line(margin, band_bottom, A4_W - margin, band_bottom)

    c.setFillColor(HexColor("#1A1D21"))
    c.setFont(font, size)
    max_width = A4_W - 2 * margin - 8
    text = _fit(spec.text(), font, size, max_width)
    c.drawString(margin + 4, band_bottom + (band - size) / 2 + 1, text)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf)
