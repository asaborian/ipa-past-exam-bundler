#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""結合PDFのレイアウトを印刷向けに整える。

- 全ページを A4 縦に正規化する（元のサイズが混在していても均等化）
- 元コンテンツは回転を正規化したうえで、印刷余白を確保して A4 内に収める
- ヘッダは用紙端から十分離れた上部帯に描画し、本文と重ならないようにする
"""

from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, Transformation
from pypdf.generic import RectangleObject
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# A4 縦 (pt)
A4_W, A4_H = 595.276, 841.890
# ヘッダ帯の用紙端からの距離 8mm = 22.68pt（印刷不能域 5mm より内側）
DEFAULT_MARGIN = 22.68
HEADER_GAP = 0.0  # 原寸配置のため本文との間隔は不要（上部余白に重ねる）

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
    """利用できる日本語フォントの reportlab 登録名を返す。空文字は不可。"""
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


def _overlay(spec: HeaderSpec, band: float, margin: float,
             font: str, size: float) -> PdfReader:
    """A4 面上の余白内にヘッダ帯を描画したオーバーレイ PDF を返す。"""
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


def _normalize_rotation(page) -> tuple[float, float]:
    """回転を畳み込んで /Rotate を 0 にし、表示時の幅・高さを返す。"""
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    rot = int(page.rotation or 0) % 360
    if rot == 90:
        # /Rotate 90 (時計回り) を畳み込むには -90° の変換が必要
        page.add_transformation(Transformation().rotate(-90).translate(0, width))
        width, height = height, width
    elif rot == 180:
        page.add_transformation(Transformation().rotate(180).translate(width, height))
    elif rot == 270:
        # /Rotate 270 は +90° の変換で正しい向きになる
        page.add_transformation(Transformation().rotate(90).translate(height, 0))
        width, height = height, width
    if rot:
        page.rotation = 0
    return width, height


def _set_a4_boxes(page) -> None:
    box = RectangleObject((0, 0, A4_W, A4_H))
    for name in ("mediabox", "cropbox", "trimbox", "bleedbox", "artbox"):
        setattr(page, name, box)


def apply_print_layout(
    bundle,
    spans: list[tuple[int, int, HeaderSpec]],
    logger: logging.Logger,
    font: str = "",
    band: float = 14.0,
    size: float = 8.0,
    margin: float = DEFAULT_MARGIN,
) -> int:
    """全ページを A4 化し、ヘッダを描画したページ数を返す。

    元コンテンツは縮小せず原寸のまま A4 の中央に配置する。ヘッダは元PDFの
    上部余白に重ねるだけなので、本文・図表の文字サイズは変わらない。
    A4 より大きなページのみ、収めるために縮小する。
    font が空文字の場合はヘッダを描画しないが、A4 正規化は必ず行う。
    """
    lookup: dict[int, HeaderSpec] = {}
    for start, end, spec in spans:
        for idx in range(start, end + 1):
            lookup[idx] = spec

    header_on = bool(font)
    drawn = 0
    shrunk = 0
    for idx, page in enumerate(bundle.pages):
        src_w, src_h = _normalize_rotation(page)
        scale = 1.0
        # 微差（A4=841.89pt に対して 842.0pt など）で縮小しないよう 0.5pt の余裕を持たせる
        if src_w > A4_W + 0.5 or src_h > A4_H + 0.5:
            scale = min(A4_W / src_w, A4_H / src_h)
            shrunk += 1
        tx = (A4_W - scale * src_w) / 2
        ty = (A4_H - scale * src_h) / 2
        if scale != 1.0 or tx or ty:
            page.add_transformation(Transformation().scale(scale).translate(tx, ty))
        _set_a4_boxes(page)

        spec = lookup.get(idx)
        if header_on and spec is not None:
            page.merge_page(_overlay(spec, band, margin, font, size).pages[0])
            drawn += 1
    if shrunk:
        logger.info("A4 を超える元サイズのため %d ページのみ縮小しました", shrunk)
    return drawn
