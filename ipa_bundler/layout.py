"""PDFページをA4縦の印刷レイアウトへそろえる部品。

やることは3つです。

- 元コンテンツは原寸のままA4中央へ配置します（A4より大きいときだけ縮小）。
- ページの回転情報（`/Rotate`）を中身に畳み込み、正立させます。
- ヘッダは元PDF上部の余白に重ねる前提で描きます（本文位置の回避や
  重なり検出はしません）。

入力はすでに集められた `PdfWriter`（これから1つのPDFになるページの集まり）で、
この関数はそのページを直接書き換えます。新しいPDFは作りません。
"""

from __future__ import annotations

import logging

from pypdf import Transformation
from pypdf.generic import RectangleObject

from .header import HeaderSpec, make_overlay

# A4 縦 (pt)。pt は印刷の長さの単位で、72pt = 25.4mm です。
A4_W, A4_H = 595.276, 841.890
# ヘッダ帯の用紙端からの距離 8mm = 22.68pt（印刷できない端の領域 5mm より内側に置きます）
DEFAULT_MARGIN = 22.68


def _normalize_rotation(page) -> tuple[float, float]:
    """回転を畳み込んで `/Rotate` を 0 にし、表示時の幅・高さを返す。

    PDFには「ページ自体は横向きに描いておき、表示するときに回転させる」
    という指定（`/Rotate 90` など）があります。
    このままA4の箱に入れると向きがおかしくなるため、
    回転を中身の描画変換として取り込み（畳み込み）、
    指定自体は `0` に戻します。そのうえで、画面上で実際に見える幅・高さを返します。
    """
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
    """ページの大きさを表す箱（mediaboxなど）をすべてA4縦にそろえる。

    PDFには「ページの大きさ」を表す箱が複数種類あります。
    どれを参照するかは見るソフト次第なので、全部を同じA4の箱にしておくと
    どのソフトで開いても同じ大きさに見えます。
    """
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

    処理の順番（ページごと）:

    1. 回転を正立させる（`_normalize_rotation`）
    2. A4より大きいページだけ、A4に収まるよう縮小する
    3. 元の中身をA4の中央に置く
    4. ページの箱をA4にそろえる
    5. ヘッダを重ねる（同じ内容のヘッダは使い回して高速化します）

    Args:
        bundle: 書き換える対象の `PdfWriter`。
        spans: `(開始ページ, 終了ページ, ヘッダ内容)` の一覧。
               ページ番号は **0始まり** で、両端を含みます。
        logger: 経過を記録するロガー。
        font: ヘッダ用フォントの登録名。空文字ならヘッダなしです。
        band: ヘッダ帯の高さ（pt）。
        size: ヘッダ文字のサイズ（pt）。
        margin: 用紙端からヘッダ帯までの距離（pt）。

    Returns:
        ヘッダを描いたページ数。
    """
    # ページ番号 -> ヘッダ、という対応表を作ります。
    # spans が「この範囲はこのヘッダ」と表しているためです。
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
