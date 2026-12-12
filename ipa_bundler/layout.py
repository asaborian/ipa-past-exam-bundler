#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PDFページをA4縦の印刷レイアウトへ正規化する。

- 元コンテンツは原寸のままA4中央へ配置（A4超過時のみ縮小）
- 回転（/Rotate 90/180/270）をコンテンツに畳み込んで正立させる
- ヘッダは元PDFの上部余白に収まる前提で重ねる（本文位置の回避や重なり検出はしない）
"""

from __future__ import annotations

import logging

from pypdf import Transformation
from pypdf.generic import RectangleObject

from .header import HeaderSpec, make_overlay

# A4 縦 (pt)
A4_W, A4_H = 595.276, 841.890
# ヘッダ帯の用紙端からの距離 8mm = 22.68pt（印刷不能域 5mm より内側）
DEFAULT_MARGIN = 22.68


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
    """全ページを A4 化し、ヘッダを描画したページ数を返す。"""
    lookup: dict[int, HeaderSpec] = {}
    for start, end, spec in spans:
        for idx in range(start, end + 1):
            lookup[idx] = spec

    header_on = bool(font)
    drawn = 0
    shrunk = 0
    # 同一仕様のヘッダはページごとに作り直さず使い回す
    overlays: dict[tuple[str, float, float, str, float], object] = {}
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
            key = (spec.text(), band, margin, font, size)
            overlay = overlays.get(key)
            if overlay is None:
                overlay = make_overlay(spec, band, margin, font, size).pages[0]
                overlays[key] = overlay
            page.merge_page(overlay)
            drawn += 1
    if shrunk:
        logger.info("A4 を超える元サイズのため %d ページのみ縮小しました", shrunk)
    return drawn
