"""PDF から該当する「問N」のページ範囲を特定する部品。

どうやって決めるかの優先順位（上から順に試し、最初に成功したものを採用します）:

1. `page_overrides.json` による手動指定（`override`）
   人がファイルでページ範囲を指定した場合です。最優先されます。
2. PDF のテキスト層から見出しを探す（`text`）
   PDFの中に文字データがある場合です。OCRより確実で速いです。
3. 画像化 + ローカル OCR（`tesseract`）で見出しを探す（`ocr`）
   画像だけのPDFで使います。文字を誤読することがあるため、
   条件を見て信頼度（`high` / `medium` / `low`）を付けます。
4. いずれも失敗した場合は冊子全体を採用する（`fallback`）
   問題を見落とさないための最後の手段です。「要確認」として記録します。

ページ番号の数え方に注意してください。
このファイルの中ではページを **0始まり**（先頭ページが `0`）で扱います。
人が見る表示（`report.csv` など）では `+1` して 1始まりに直します。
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

from .ocr import ocr_page_texts, tesseract_command

# OCR は「問」を「間」や「癌」と、「1」を「]」や「l」と誤認することがあるため、
# それらの文字も「見出しの候補」として扱います（ただし信頼度は下がります）。
_OCR_HEAD = re.compile(r"^([問間癌])\s*([\d\]lI]+)")
# OCRの誤読文字を、本来の数字に直す対応表です（1桁ずつ置き換えます）。
_OCR_DIGIT = {"]": "1", "l": "1", "I": "1"}

# 判定ロジックを変更したら、この番号を上げて旧キャッシュを無効化してください。
_LOCATION_CACHE_VERSION = 3
# テキスト層から見出しを探すときの形：行全体が「問N」だけの行です。
_TEXT_HEAD = re.compile(r"^問\s*(\d+)$")

# 一覧表の「問N」セルを見出しと誤認しないための検出用語です。
# 「問題一覧」という見出しがあるページは一覧表なので、本文の開始とは扱いません。
_QUESTION_LIST = re.compile(r"問\s*題\s*一\s*覧")

# 問題冊子の末尾に付く「メモ用紙」「試験の注意書き」の検出用語です。
# これらの言葉がページの末尾に現れたら、そのページは問題ではないと判断します。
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
    """該当する問のページ範囲と、どうやって決めたかの結果。

    Attributes:
        pages: 対象ページの一覧（**0始まり**。先頭ページが `0`）。
        method: 判定方法。`override` / `text` / `ocr` / `fallback` のいずれか。
        confidence: 信頼度。`high` / `medium` / `low` / `manual` / `none`。
        review: 要確認の理由。空文字なら確認不要です。
        trimmed: 末尾の「メモ用紙・注意書き」として除外したページ数。
        key_pages: 冒頭に追加した正解表ページの一覧（**0始まり**）。
    """

    pages: list[int]  # 0-based
    method: str  # override / text / ocr / fallback
    confidence: str  # high / medium / low / manual / none
    review: str = ""
    trimmed: int = 0  # 末尾のメモ用紙・注意書きとして除外したページ数
    key_pages: list[int] = field(default_factory=list)  # 追加した正解表ページ(0-based)

    @property
    def detail(self) -> str:
        """人が読める形のページ範囲文字列（1始まり）を返す。

        例: `pages=[2, 3, 4]` なら `"3-5"`、
        末尾を2ページ除外したら `"3-5 (末尾2頁除外)"` のようになります。
        """
        if not self.pages:
            return "0ページ"
        suffix = f" (末尾{self.trimmed}頁除外)" if self.trimmed else ""
        if self.key_pages:
            pages = ",".join(str(i + 1) for i in self.key_pages)
            suffix += f" (+正解表p{pages})"
        return f"{self.pages[0] + 1}-{self.pages[-1] + 1}{suffix}"


def _norm(value: str) -> str:
    """全角・半角などの表記ゆれをそろえる（Unicode正規化）。

    たとえば全角数字の `１` を半角の `1` に直します。
    PDFやOCRの出力は表記が揺れやすいため、最初にそろえてから比べます。
    """
    return unicodedata.normalize("NFKC", value or "")


def parse_page_range(spec: str | None, total: int) -> list[int]:
    """`'3-6,9'` のような手動指定を、0始まりのページ番号の一覧に直す。

    書き方の決まり:

    - 範囲は `3-6` のように「開始-終了」で書きます（1始まりで書きます）。
    - 複数の範囲や単ページは `,` で区切れます（例: `'3-6,9'`）。
    - 範囲が冊子の外にはみ出していたら、冊子の範囲内に収めます（切り捨て）。
    - `None` や空文字の場合は全ページを返します（指定なし、という意味です）。
    - 範囲が空になる指定（例: `'99'` で3ページだけの冊子）も全ページにします。
      「0ページ出力して問題を消す」事故を防ぐためです。

    Raises:
        ValueError: 数字でない文字が入っていた場合。
    """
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
    """先頭付近のページに「フォント」の情報があるかで、テキスト層の有無を簡単に判定する。

    画像だけのPDFに対してテキスト抽出を試みると、たいへん時間がかかります。
    そのため、最初にフォントの有無だけを軽く確認し、
    テキスト層が無さそうならOCRへ進む、という順番にします。

    Returns:
        テキスト層があると見込めれば `True`、無ければ `False`。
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
    """問題一覧ページかどうかを判定する（先頭付近に出る見出しで判定します）。

    一覧表には「問1」「問2」…がセルとして並んでいます。
    これを見出しと誤認すると、本文の先頭を間違えます。
    そのため先頭8行以内に「問題一覧」という見出しがあれば一覧ページとみなします。
    （本文の中に偶然この言葉が出てきても、見出しとして扱わないよう上限を決めています。）
    """
    lines = [line.strip() for line in _norm(text).splitlines() if line.strip()]
    return any(_QUESTION_LIST.search(line) for line in lines[:8])


def headings_from_texts(page_texts: list[str]) -> list[tuple[int, int]]:
    """ページ別テキストから `(ページ番号, 問番号)` の一覧を取り出す。

    ページ番号は **0始まり** です。
    「問N」だけの行を本文の見出しとして数えます。
    問題一覧ページの「問N」セルは数えません（`_is_question_list_page` を参照）。
    重複は取り除き、ページ順に並べて返します。
    """
    heads: list[tuple[int, int]] = []
    for idx, text in enumerate(page_texts):
        if _is_question_list_page(text):
            continue
        for line in _norm(text).splitlines():
            if m := _TEXT_HEAD.match(line.strip()):
                heads.append((idx, int(m.group(1))))
    return sorted(set(heads))


def ocr_headings(page_text: str, top_lines: int = 5) -> list[tuple[int, str, int]]:
    """OCRテキストの先頭付近から `(問番号, 読めた文字, 行位置)` を取り出す。

    問題の見出しはページの上の方にあるはずなので、先頭 `top_lines` 行だけを
    見ます。本文の途中に「問2…」と書かれていても見出しとはみなしません。

    戻り値の各要素:
        - 問番号: 読み取った数字（誤読文字は `_OCR_DIGIT` で直します）
        - 読めた文字: 実際に読めた1文字（`問` / `間` / `癌`）。
          `問` 以外ならOCRの誤読の可能性が高いため、信頼度判定に使います。
        - 行位置: ページ先頭から何行目か（0始まり）。
          見出しが上の方にあるほど信頼できるため、判定に使います。
    """
    lines = [line for line in (_norm(x).strip() for x in page_text.splitlines()) if line]
    if _is_question_list_page(page_text):
        return []
    heads: list[tuple[int, str, int]] = []
    for pos, line in enumerate(lines[:top_lines]):
        if m := _OCR_HEAD.match(line):
            token = m.group(2)
            num = int("".join(_OCR_DIGIT.get(ch, ch) for ch in token))
            heads.append((num, m.group(1), pos))
    return heads


def range_from_headings(
    headings: list[tuple[int, int]], qnum: int, total: int
) -> list[int] | None:
    """見出しの一覧から、対象の問のページ範囲（0始まり）を決める。

    ルールは単純です。

    - 開始ページは、対象の問の最初の見出しがあるページです。
    - 終了ページは、次の別の問の見出しの直前のページです。
      次の問が無ければ冊子の最後のページまでです。

    対象の問の見出しが無ければ `None` を返します（呼び出し側がOCRなどに切り替えます）。
    """
    starts = [idx for idx, num in headings if num == qnum]
    if not starts:
        return None
    start = starts[0]
    next_idx = next((idx for idx, num in headings if idx > start and num != qnum), None)
    end = total - 1 if next_idx is None else max(start, next_idx - 1)
    return list(range(start, end + 1))


def pdf_page_texts(reader: PdfReader, pdf_path: Path) -> list[str]:
    """テキスト層のある PDF のページ別テキストを返す（取れないページは空文字）。

    poppler の `pdftotext` が使える場合はこちらを使います
    （Python製の `pypdf` で取り出すより圧倒的に速いためです）。
    無ければ `pypdf` に切り替えます（フォールバック）。

    戻り値はページ順の文字列リストです。添字は0始まりのページ番号に対応します。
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
                # pdftotext はページの区切りに改ページ文字（\f）を入れます。
                # それで割ると「ページごとのテキスト」のリストになります。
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
    """メモ用紙・試験の注意書きのページかどうかを判定する。

    判定ルール:

    - 「メモ用紙」という言葉があれば、その時点で注意書きページとみなします。
    - それ以外の注意書きの言葉（退室・監督・机上など）は、
      2つ以上そろったときだけ注意書きページとみなします。
      本文中に言葉が1つ出てきただけで除外しないためです。
    """
    if re.search(r"メ\s*モ\s*用\s*紙", text):
        return True
    return sum(1 for marker in _TRAIL_MARKERS if marker.search(text)) >= 2


def trim_trailing_pages(
    pages: list[int], texts: list[str], logger: logging.Logger, label: str
) -> tuple[list[int], int]:
    """選択範囲の末尾から、非問題ページ（メモ用紙・注意書き）を除く。

    末尾から順に見て、注意書きページである間だけを取り除きます。
    途中に本文ページがあれば、そこで止まります（真ん中は削りません）。

    Returns:
        `(残したページの一覧, 除外したページ数)`。
        どんな場合でも最低1ページは残します（0ページ出力の事故を防ぐためです）。
    """
    kept = list(pages)
    removed = 0
    while len(kept) > 1 and 0 <= kept[-1] < len(texts) and _is_trailing_page(texts[kept[-1]]):
        kept.pop()
        removed += 1
    if removed:
        logger.info("%s: 末尾のメモ用紙・注意書き %d ページを除外", label, removed)
    return kept, removed


def _is_answer_key_page(text: str) -> bool:
    """「問番号と正解」の表が載っているページかどうかを判定する。

    「正解」という言葉があり、次を満たすときに正解表ページとみなします。

    - 「問番号」という見出しがある、または
    - 「問」という字が3回以上出てくる（表の中で問番号が並んでいるため）
    """
    return "正解" in text and ("問番号" in text or text.count("問") >= 3)


def prepend_answer_key(
    pages: list[int], page_texts: list[str], qnum: int, logger: logging.Logger
) -> tuple[list[int], list[int]]:
    """FE/SG の解答例は冒頭に全問の正解表、その後に出題趣旨がある。

    出題趣旨だけでは正解が分からないため、正解表が複数ページに続く場合も
    先頭から連続する正解表ページをすべて追加します。

    Returns:
        `(正解表を先頭に足したページ一覧, 足した正解表ページの一覧)`。
        正解表が無ければ元のページ一覧をそのまま返します。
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
    """キャッシュを使わずに該当する問のページ範囲を判定する（本体）。

    手順は次のとおりです。

    1. 手動指定（`override`）があればそれを採用します。
    2. テキスト層から見出しを探します（見つかれば `text` 判定）。
    3. 見つからなければOCRで見出しを探します（`ocr` 判定。信頼度付き）。
    4. どれも失敗したら冊子全体を採用します（`fallback`、要確認）。

    Args:
        pdf_path: 判定するPDF（問題冊子・解答例・採点講評のいずれか）。
        qnum: 対象の問番号（例: `3` は「問3」）。
        override: `page_overrides.json` からの手動指定（例: `"3-12"`）。
                  `None` なら自動判定します。
        logger: 経過を記録するロガー。
        ocr_cache_dir: OCR結果のキャッシュ先。
        ocr_dpi: OCR時の画像解像度。
        trim_trailing: 問題冊子のときだけ `True` にし、末尾のメモ用紙などを除きます。
        answer_key: 解答例のときだけ `True` にし、冒頭の正解表ページを足します。
        jobs: OCRを並行するページ数。
    """
    reader = PdfReader(str(pdf_path))
    total = len(reader.pages)

    if override:
        return Location(parse_page_range(override, total), "override", "manual", "手動指定")

    # テキスト抽出は1PDFにつき1回だけ。画像PDFでは完全にスキップする。
    page_texts = pdf_page_texts(reader, pdf_path) if has_text_layer(reader) else []
    heads = headings_from_texts(page_texts)
    if heads:
        pages = range_from_headings(heads, qnum, total)
        if pages:
            trimmed = 0
            if trim_trailing:
                pages, trimmed = trim_trailing_pages(pages, page_texts, logger, f"問{qnum}")
            key_pages: list[int] = []
            if answer_key:
                pages, key_pages = prepend_answer_key(pages, page_texts, qnum, logger)
            return Location(pages, "text", "high", trimmed=trimmed, key_pages=key_pages)
        logger.info("テキスト層に問%d が無いため OCR に切り替え", qnum)

    if tesseract_command() is None:
        return Location(
            list(range(total)),
            "fallback",
            "none",
            "tesseract が利用できず OCR 不可 (冊子全体を採用)",
        )

    # OCRを途中で打ち切るための覚え書きです。
    # 「対象の問」と「次の問」の両方の見出しが揃った時点で範囲が確定するため、
    # それ以降のページはOCRしなくて済みます（速さのための工夫です）。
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
    next_idx = next((i for i, num, _, _ in ocr_heads if i > start and num != qnum), None)
    end = total - 1 if next_idx is None else max(start, next_idx - 1)
    pages = list(range(start, end + 1))
    trimmed = 0
    if trim_trailing:
        pages, trimmed = trim_trailing_pages(pages, texts, logger, f"問{qnum}")
    key_pages: list[int] = []
    if answer_key:
        pages, key_pages = prepend_answer_key(pages, texts, qnum, logger)

    # 信頼度の決め方:
    #   high   … 「問」と正しく読み、先頭3行以内にあり、他の問も見つかった
    #   medium … 「問」と読めたが、見つけた見出しが対象の問だけだった
    #   low    … 上記以外（誤読文字だった・行位置が下の方だった）
    detected = {num for _, num, _, _ in ocr_heads}
    if char == "問" and pos < 3 and len(detected) >= 2:
        return Location(pages, "ocr", "high", trimmed=trimmed, key_pages=key_pages)
    if char == "問" and pos < 3:
        return Location(
            pages, "ocr", "medium", "OCR見出しが1件のみ / 境界を要確認",
            trimmed=trimmed, key_pages=key_pages,
        )
    return Location(
        pages, "ocr", "low", "OCR見出しの文字・位置が不確実 / 要確認",
        trimmed=trimmed, key_pages=key_pages,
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
    """該当する問のページ範囲と判定方法を返す（判定結果もキャッシュする）。

    `_locate_question_uncached` の結果を、JSONファイルに保存しておきます。
    次回はそのファイルを読んで、判定をやり直しません。

    キャッシュファイル名の読み方（例）:
        `<ハッシュ>_q3_t1_k0_d110_v3.json`
        - ハッシュ: PDFの中身から作った短い識別文字列
        - `q3`: 対象の問番号
        - `t1`: 末尾ページを除く処理をしたかどうか（1=した、0=しない）
        - `k0`: 正解表を足す処理をしたかどうか
        - `d110`: OCRのDPI
        - `v3`: 判定ロジックのバージョン

    手動指定（`override`）がある場合はキャッシュを一切使いません。
    人の指定が常に最新でなければならないためです。
    """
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
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return result
