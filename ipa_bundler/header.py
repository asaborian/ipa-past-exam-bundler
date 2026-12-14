"""確認用ヘッダの描画（日本語フォント選択と上部帯の文字描き）。

描画先は `layout.py` がA4化したページです。
ヘッダ文字は `#行番号 | 試験区分 | 出題年度期 | 問 | タイトル` の形式で、
幅に収まらないタイトルは `…` で省略します。

考え方としては、「透明シート（オーバーレイ）にヘッダだけを描いて、
元のページに重ねる」というやり方です。元のPDF自体は書き換えません。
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

# A4 縦 (pt) — オーバーレイの描画面。
# pt は印刷で使う長さの単位で、72pt = 25.4mm（1インチ）です。
A4_W, A4_H = 595.276, 841.890

# 日本語 TTF の候補（上から順に試します）。
# CFF/OTC は reportlab の TTFont で扱えないため、TTF を優先しています。
# `.ttc` はフォントが複数入った形式で、中にはうまく扱えないものがあります。
FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/ipafont/ipag.ttf",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
)

# 内部でフォントを呼ぶときの名前（ファイル名ではありません）。
_FONT_NAME = "BundlerJapanese"
# TTF が見つからなかったときの代替フォント。CIDフォントは reportlab 内蔵で、
# ライセンスの問題なく日本語を描けます（ただし見た目はやや素朴です）。
_CID_FONT = "HeiseiKakuGo-W5"
# 同じフォントを2回登録しないための印。再登録するとエラーになるためです。
_registered = False


@dataclass
class HeaderSpec:
    """ヘッダ1行分の表示内容（1つの過去問について決まる文字列のもと）。

    Attributes:
        row: CSV の行番号（ヘッダを除いて1始まり）。
        kubun: 試験区分（例: `"SC"`）。
        period: 出題年度期（例: `"令和6年春"`）。
        question: 問（例: `"午後 問1"`）。
        title: タイトル。
    """

    row: int
    kubun: str
    period: str
    question: str
    title: str

    def text(self) -> str:
        """ヘッダにそのまま印字する1行の文字列を返す。"""
        return f"#{self.row} | {self.kubun} | {self.period} | {self.question} | {self.title}"


def find_font(explicit: Path | None, logger: logging.Logger) -> str:
    """利用できる日本語フォントの reportlab 登録名を返す。

    探す順序は次のとおりです。

    1. `explicit`（`--header-font` で指定されたパス）
    2. 環境変数 `BUNDLER_HEADER_FONT`
    3. 既定の候補場所（`FONT_CANDIDATES`）
    4. どれも無ければ内蔵の CID フォント

    Returns:
        登録名。どうしても使えるフォントが無い場合は空文字 `""` を返します。
        呼び出し側は空文字を見たら「ヘッダなしで続行」と判断します。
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
    """幅に収まるよう末尾を `…` で省略する。

    1文字ずつ足していき、`max_width` を超える直前で止める単純な方法です。
    タイトルが長くても、ヘッダ帯からはみ出しません。
    """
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
    """A4 面上部の固定位置にヘッダ帯を描画したオーバーレイ PDF を返す。

    PDF の座標は左下が原点で、上に行くほど数字が大きくなります。
    そのため帯の上端は `A4_H - margin`、下端はそこから `band` 下がった位置です。
    帯の背景には薄い灰色を塗り、下線を引いて本文と区切ります。

    Args:
        spec: 描く文字列のもと。
        band: ヘッダ帯の高さ（pt）。
        margin: 用紙の端から帯までの距離（pt）。
        font: `find_font` が返した登録名。
        size: 文字のサイズ（pt）。
    """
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
