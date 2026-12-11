#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""年度表記の解釈と、IPA公式ページからのPDFリンク解析。"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from errors import SkipRecord

if TYPE_CHECKING:  # 実行時は import 不要（型ヒントのみ）
    from fetcher import Fetcher

IPA_BASE = "https://www.ipa.go.jp/shiken/mondai-kaiotu/"
PAGE_URL = "{base}{slug}.html"

# 年度表記 -> (年度ページ slug, 期). 平成20年度以前は対象外。
_SEASON_MARK = {"haru": "春期", "aki": "秋期", "oct": "10月", "special": "特別試験"}

# 試験区分が CBT に移行し、このページでは扱えない組み合わせ
CBT_MOVED_KUBUN = {"FE", "SG"}
CBT_MOVED_FROM = (5, 0)  # 令和5年度以降

_LINK_CACHE: dict[tuple[str, str, str, str], dict[str, str]] = {}


def parse_period(value: str) -> tuple[str, str]:
    """'令和6年春' -> ('2024r06', 'haru') のように変換する。"""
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
    """令和5年度以降の FE/SG は別サイト公開のため対象外。"""
    if kubun not in CBT_MOVED_KUBUN:
        return
    if "令和" not in period:
        return
    if period.startswith("令和元年"):
        return
    m = re.match(r"令和(\d+)年", period)
    if m and (int(m.group(1)), 0) >= CBT_MOVED_FROM:
        raise SkipRecord("令和5年度以降のFE/SGはCBT移行のため別サイト掲載")


def parse_question(question: str) -> tuple[str, int]:
    """'午後Ⅰ 問3' -> ('午後Ⅰ', 3)"""
    s = unicodedata.normalize("NFKC", question or "").strip()
    m = re.search(r"問\s*(\d+)", s)
    if not m:
        raise SkipRecord(f"問番号を解釈できません: {question!r}")
    bu = s[: m.start()].strip()
    bu = {"午後I": "午後Ⅰ", "午後II": "午後Ⅱ"}.get(bu, bu)
    return bu, int(m.group(1))


def _label_to_kind(label: str) -> str | None:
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

    年度ページのBeautifulSoup解析は同じ組み合わせで何度も発生するため、
    実行中は結果をキャッシュする。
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

    raise SkipRecord(
        f"該当PDFが見つからない (slug={slug}, 期={marker}, 区分={kubun}, 午後={bu})"
    )
