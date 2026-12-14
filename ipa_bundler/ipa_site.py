"""年度表記の解釈と、IPA公式ページからのPDFリンク解析。

このファイルは2つの仕事をします。

1. `parse_period`: CSV の `令和6年春` のような表記を、
   IPA の年度ページのURLの一部（例: `2024r06`）と期（春期／秋期など）に変換します。
2. `find_pdf_urls`: その年度ページ（HTML）の中から、
   対象の試験区分・期・午後のPDFリンク（問題冊子／解答例／採点講評）を探します。

PDF自体のダウンロードはここでは行いません（`fetcher.py` の担当です）。
ここで扱うのは「どこから取ってくるか」の住所を決める部分です。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .errors import FetchError, SkipRecord

if TYPE_CHECKING:  # 実行時は import 不要（型ヒントのみに使う）
    # 型チェックのときだけ必要な読み込みです。実行時は不要なので分けています。
    from fetcher import Fetcher

IPA_BASE = "https://www.ipa.go.jp/shiken/mondai-kaiotu/"
PAGE_URL = "{base}{slug}.html"

# 年度表記 -> (年度ページ slug, 期)。平成20年度以前は対象外です。
# 期の内部コードと、年度ページの見出しに書かれている文字の対応です。
#   haru     -> 春期
#   aki      -> 秋期
#   oct      -> 10月（令和2年10月試験のような特殊ケース）
#   special  -> 特別試験（平成23年春など）
_SEASON_MARK = {"haru": "春期", "aki": "秋期", "oct": "10月", "special": "特別試験"}

# 試験区分が CBT（コンピュータを使った受験方式）に移行し、
# このページでは扱えなくなった組み合わせです。
CBT_MOVED_KUBUN = {"FE", "SG"}
CBT_MOVED_FROM = (5, 0)  # 令和5年度以降（(5, 0) は比較用の番地です）

# 実行中に見つけたPDFリンクを覚えておくメモリ上の控えです。
# 同じ年度・区分を何行も処理するとき、HTMLを何度も解析し直さないためです。
# ファイルへのキャッシュ（`fetcher.py`）とは別物で、実行が終われば消えます。
_LINK_CACHE: dict[tuple[str, str, str, str], dict[str, str]] = {}


def parse_period(value: str) -> tuple[str, str]:
    """CSV の `出題年度期` を (年度ページのslug, 期) に変換する。

    例:
        `'令和6年春'` -> `('2024r06', 'haru')`
        西暦への換算は `2018 + 令和の年数` で求めます（令和6年 = 2024年）。

    Raises:
        SkipRecord: 平成20年度以前、または表記を解釈できない場合。
                    いずれも「対象外」としてスキップされるべき行です。
    """
    s = (value or "").strip()
    if m := re.fullmatch(r"平成(\d+)年(春|秋)", s):
        heisei, season = int(m.group(1)), m.group(2)
        if heisei <= 20:
            raise SkipRecord("平成20年度以前はIPA公式サイト掲載対象外")
        # 平成23年度春期は東日本大震災で中止となり、IPAは「特別試験」として実施した。
        # CSV の「平成23年春」はこの特別試験を指す。
        if heisei == 23 and season == "春":
            return "2011h23", "special"
        return f"{1988 + heisei:04d}h{heisei:02d}", "haru" if season == "春" else "aki"
    if m := re.fullmatch(r"令和元年(春|秋)", s):
        return "2019h31", "haru" if m.group(1) == "春" else "aki"
    if m := re.fullmatch(r"令和(\d+)年(春|秋)", s):
        reiwa, season = int(m.group(1)), m.group(2)
        return f"{2018 + reiwa:04d}r{reiwa:02d}", "haru" if season == "春" else "aki"
    if m := re.fullmatch(r"令和(\d+)年10月", s):
        return f"{2018 + int(m.group(1)):04d}r{int(m.group(1)):02d}", "oct"
    raise SkipRecord(f"年度表記を解釈できません: {s!r}")


def check_cbt_move(kubun: str, period: str) -> None:
    """令和5年度以降の FE/SG は別サイト公開のため対象外か確認する。

    Args:
        kubun: 試験区分（例: `"FE"`）。
        period: 出題年度期（例: `"令和6年春"`）。

    Raises:
        SkipRecord: 対象外の組み合わせ（FE/SG かつ令和5年以降）の場合。
    """
    if kubun not in CBT_MOVED_KUBUN:
        return
    if "令和" not in period:
        return
    if period.startswith("令和元年"):
        return
    m = re.match(r"令和(\d+)年", period)
    if m and (int(m.group(1)), 0) >= CBT_MOVED_FROM:
        raise SkipRecord("令和5年度以降のFE/SGはCBT移行のため別サイト掲載")


def _label_to_kind(label: str) -> str | None:
    """リンクの文字（例: `問題冊子`）を内部コード（`qs` など）に変換する。

    対応は次のとおりです（略語の意味は GLOSSARY.md を参照）。

    - 問題冊子 -> `qs`
    - 解答例 -> `ans`
    - 採点講評 -> `cmnt`
    - それ以外 -> `None`（対象外のリンクとして無視します）
    """
    if "問題冊子" in label:
        return "qs"
    if "解答例" in label:
        return "ans"
    if "採点講評" in label:
        return "cmnt"
    return None


def find_pdf_urls(
    fetcher: "Fetcher", slug: str, season: str, kubun: str, bu: str
) -> dict[str, str]:
    """年度ページを解析し、対象・期・試験区分の PDF URL を kind 別に返す。

    年度ページのHTMLは次のような見出しの階層になっています。

    1. `<h3>` … 期（例: `2024年春期`）
    2. `<h4>` … 試験区分（例: `高度情報処理技術者（SC）`）
    3. `<dt>` … 午後などの区分（例: `午後Ⅰ`）
    4. `<dd>` … そのPDFへのリンク集

    希望の期のセクションだけを順にたどり、テスト区分と区分名が合う場所の
    リンクを集めます。同じ組み合わせは実行中に `_LINK_CACHE` へ覚えておき、
    HTMLの解析を繰り返しません。

    Args:
        fetcher: HTMLを取得する部品（キャッシュ付き）。
        slug: 年度ページの識別子（例: `"2024r06"`）。
        season: 期の内部コード（`"haru"` / `"aki"` / `"oct"` / `"special"`）。
        kubun: 試験区分（例: `"SC"`）。
        bu: 午後の区分（例: `"午後Ⅰ"`、`"午後"`）。

    Returns:
        `{"qs": 問題冊子のURL, "ans": 解答例のURL, "cmnt": 採点講評のURL}`
        の形の辞書。見つからなかった種類は含まれません。

    Raises:
        FetchError: 対象のPDFが1つも見つからなかった場合。
                    これは意図的な「対象外」ではなく、区分コードの間違いや
                    サイト構造の変更を知らせるためのエラーです。
    """
    key = (slug, season, kubun, bu)
    if key in _LINK_CACHE:
        return _LINK_CACHE[key]
    html_path = fetcher.get(PAGE_URL.format(base=IPA_BASE, slug=slug), "html", ".html")
    soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
    marker = _SEASON_MARK[season]

    for h3 in soup.find_all("h3"):
        if marker not in h3.get_text(" ", strip=True):
            continue

        # この期のセクション内だけを走査する
        node = h3.find_next_sibling()
        while node is not None and node.name != "h3":
            if node.name == "h4" and f"（{kubun}）" in node.get_text(" ", strip=True):
                links: dict[str, str] = {}
                inner = node.find_next_sibling()
                while inner is not None and inner.name not in ("h3", "h4"):
                    # dt/dd は <dl> や <div> の中に入れ子になっているため、
                    # 直下の兄弟に限らず配下の dt も走査する。
                    dts = [inner] if inner.name == "dt" else inner.find_all("dt")
                    for dt in dts:
                        if dt.get_text(" ", strip=True) != bu:
                            continue
                        dd = dt.find_next_sibling("dd")
                        if dd is None:
                            continue
                        for a in dd.find_all("a", href=True):
                            kind = _label_to_kind(a.get_text(" ", strip=True))
                            if kind:
                                links[kind] = urljoin(IPA_BASE, a["href"])
                    inner = inner.find_next_sibling()
                if links:
                    _LINK_CACHE[key] = links
                    return links
            node = node.find_next_sibling()

    # 対象外のスキップではなくエラーとして報告する
    # （サイト構造の変更や試験区分コードの誤りに気づけるように）。
    raise FetchError(
        f"該当PDFが見つからない (slug={slug}, 期={marker}, 区分={kubun}, 午後={bu})"
    )
